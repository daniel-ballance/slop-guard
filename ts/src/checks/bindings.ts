import {
  getNodeArrayProp,
  getNodeProp,
  getStringProp,
  isRecord,
  staticStringValue,
  unwrapExpr,
  walkAst,
  type AstNode,
} from "../syntax.ts";

interface Scope {
  readonly outer: Scope | undefined;
  readonly names: Map<string, AstNode>;
}

export function nameOf(node: AstNode | null): string {
  return node ? (getStringProp(node, "name") ?? staticStringValue(node) ?? "") : "";
}

const FUNCTION_TYPES = new Set([
  "FunctionExpression",
  "ArrowFunctionExpression",
  "FunctionDeclaration",
]);
const BLOCK_TYPES = new Set([
  "BlockStatement",
  "CatchClause",
  "ForStatement",
  "ForOfStatement",
  "ForInStatement",
  "TSModuleBlock",
]);

function declare(scope: Scope, pattern: AstNode | null) {
  if (!pattern) return;
  if (pattern.type === "Identifier") scope.names.set(nameOf(pattern), pattern);
  else if (pattern.type === "ObjectPattern") {
    for (const p of getNodeArrayProp(pattern, "properties"))
      declare(scope, getNodeProp(p, "value") ?? getNodeProp(p, "argument"));
  } else if (pattern.type === "ArrayPattern") {
    for (const item of getNodeArrayProp(pattern, "elements")) declare(scope, item);
  } else if (pattern.type === "AssignmentPattern") declare(scope, getNodeProp(pattern, "left"));
  else if (pattern.type === "RestElement") declare(scope, getNodeProp(pattern, "argument"));
}

function scopeFor(node: AstNode, outer: Scope | undefined): Scope {
  const fn = FUNCTION_TYPES.has(node.type);
  if (outer && node.type === "FunctionDeclaration") declare(outer, getNodeProp(node, "id"));
  const scope =
    !outer || fn || BLOCK_TYPES.has(node.type)
      ? { outer, names: new Map<string, AstNode>() }
      : outer;
  if (fn) {
    for (const p of getNodeArrayProp(node, "params")) declare(scope, p);
    if (node.type === "FunctionExpression") declare(scope, getNodeProp(node, "id"));
  }
  if (node.type === "VariableDeclarator") declare(scope, getNodeProp(node, "id"));
  if (node.type === "CatchClause") declare(scope, getNodeProp(node, "param"));
  if (node.type.startsWith("Import")) declare(scope, getNodeProp(node, "local"));
  return scope;
}

export class Bindings {
  readonly parent = new Map<AstNode, AstNode>();
  readonly #scopes = new Map<AstNode, Scope>();
  readonly references = new Map<AstNode, AstNode[]>();
  constructor(program: AstNode) {
    walkAst(program, (node, parents) => {
      const parent = parents.at(-1);
      if (parent) this.parent.set(node, parent);
      this.#scopes.set(node, scopeFor(node, parent ? this.#scopes.get(parent) : undefined));
    });
    for (const [node, parent] of this.parent) {
      if (node.type !== "Identifier" || this.isKey(node, parent)) continue;
      const id = this.binding(node);
      if (id && id !== node) {
        const refs = this.references.get(id) ?? [];
        refs.push(node);
        this.references.set(id, refs);
      }
    }
  }
  private isKey(node: AstNode, parent: AstNode) {
    return (
      !parent["computed"] &&
      (parent["key"] === node || parent["property"] === node || parent["imported"] === node)
    );
  }
  binding(node: AstNode): AstNode | undefined {
    if (node.type !== "Identifier") return undefined;
    const name = nameOf(node);
    let scope = this.#scopes.get(node);
    while (scope) {
      const id = scope.names.get(name);
      if (id) return id;
      scope = scope.outer;
    }
    return undefined;
  }
  declaration(node: AstNode) {
    const id = this.binding(node);
    return id ? this.parent.get(id) : undefined;
  }
  imported(node: AstNode, modules: readonly string[]) {
    const item = this.declaration(node);
    if (!item?.type.startsWith("Import")) return null;
    const parent = this.parent.get(item);
    const source = parent && staticStringValue(getNodeProp(parent, "source"));
    if (!source || !modules.includes(source.replace(/^node:/, ""))) return null;
    return nameOf(getNodeProp(item, "imported")) || "default";
  }
  value(node: AstNode): AstNode {
    let current = unwrapExpr(node);
    const seen = new Set<AstNode>();
    while (current.type === "Identifier" && !seen.has(current)) {
      seen.add(current);
      const id = this.binding(current);
      const decl = id ? this.parent.get(id) : undefined;
      if (decl?.type === "FunctionDeclaration") return decl;
      if (decl?.type !== "VariableDeclarator" || this.parent.get(decl)?.["kind"] !== "const") break;
      const init = getNodeProp(decl, "init");
      if (!init) break;
      current = unwrapExpr(init);
    }
    return current;
  }
  string(node: AstNode | null, budget = { left: 256 }): string | null {
    if (!node || --budget.left < 0) return null;
    const value = this.value(node);
    if (value.type === "BinaryExpression" && value["operator"] === "+") {
      const a = this.string(getNodeProp(value, "left"), budget);
      const b = this.string(getNodeProp(value, "right"), budget);
      return a !== null && b !== null ? a + b : null;
    }
    if (value.type === "TemplateLiteral") return this.template(value, budget);
    return value.type === "Literal" ? staticStringValue(value) : null;
  }
  private template(node: AstNode, budget: { left: number }) {
    const parts = getNodeArrayProp(node, "expressions");
    let result = "";
    for (const [i, q] of getNodeArrayProp(node, "quasis").entries()) {
      const value = q["value"];
      if (!isRecord(value) || typeof value["cooked"] !== "string") return null;
      result += value["cooked"];
      const part = parts[i];
      if (part) {
        const str = this.string(part, budget);
        if (str === null) return null;
        result += str;
      }
    }
    return result;
  }
}

const cache = new WeakMap<AstNode, Bindings>();
export function bindingsFor(program: AstNode): Bindings {
  let bindings = cache.get(program);
  if (!bindings) {
    bindings = new Bindings(program);
    cache.set(program, bindings);
  }
  return bindings;
}
