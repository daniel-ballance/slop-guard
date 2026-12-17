/**
 * Accessible order creation form with client-side validation and keyboard-friendly controls.
 */

import { useRef, useState, type FormEvent, type JSX } from "react";
import { CreateOrderInputSchema, type CreateOrderInput } from "../../../domain/order.ts";
import { useFocusAlert } from "../hooks/useFocusAlert.ts";

export interface OrderFormProps {
  readonly busy: boolean;
  readonly onSubmitOrder: (input: CreateOrderInput) => Promise<boolean>;
}

interface TextFieldProps {
  readonly id: string;
  readonly label: string;
  readonly name: string;
  readonly type: "email" | "text" | "number";
  readonly value: string;
  readonly min?: number;
  readonly max?: number;
  readonly onChange: (next: string) => void;
}

interface FormDraft {
  readonly customerEmail: string;
  readonly itemSku: string;
  readonly quantity: string;
  readonly unitPriceCents: string;
}

function TextField(props: TextFieldProps): JSX.Element {
  return (
    <div>
      <label htmlFor={props.id}>{props.label}</label>
      <input
        id={props.id}
        name={props.name}
        type={props.type}
        min={props.min}
        max={props.max}
        required
        value={props.value}
        onChange={(event) => {
          props.onChange(event.target.value);
        }}
        style={{ display: "block", width: "100%", padding: "0.4rem" }}
      />
    </div>
  );
}

function OrderFormFields(props: {
  readonly draft: FormDraft;
  readonly onPatch: (patch: Partial<FormDraft>) => void;
}): JSX.Element {
  return (
    <>
      <TextField
        id="order-email"
        label="Customer Email"
        name="customerEmail"
        type="email"
        value={props.draft.customerEmail}
        onChange={(customerEmail) => props.onPatch({ customerEmail })}
      />
      <TextField
        id="order-sku"
        label="Item SKU"
        name="itemSku"
        type="text"
        value={props.draft.itemSku}
        onChange={(itemSku) => props.onPatch({ itemSku })}
      />
      <TextField
        id="order-qty"
        label="Quantity"
        name="quantity"
        type="number"
        min={1}
        max={100}
        value={props.draft.quantity}
        onChange={(quantity) => props.onPatch({ quantity })}
      />
      <TextField
        id="order-price"
        label="Unit Price (cents)"
        name="unitPriceCents"
        type="number"
        min={100}
        value={props.draft.unitPriceCents}
        onChange={(unitPriceCents) => props.onPatch({ unitPriceCents })}
      />
    </>
  );
}

/**
 * Render an accessible form for submitting new orders.
 */
export function OrderForm({ busy, onSubmitOrder }: OrderFormProps): JSX.Element {
  const [draft, setDraft] = useState<FormDraft>({
    customerEmail: "",
    itemSku: "WIDGET-100",
    quantity: "2",
    unitPriceCents: "1500",
  });
  const [validationError, setValidationError] = useState<string | null>(null);
  const alertRef = useRef<HTMLParagraphElement | null>(null);
  useFocusAlert(alertRef, validationError);

  const patchDraft = (patch: Partial<FormDraft>): void => {
    setDraft((prev) => ({ ...prev, ...patch }));
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setValidationError(null);
    const parsed = CreateOrderInputSchema.safeParse({
      customerEmail: draft.customerEmail.trim(),
      itemSku: draft.itemSku.trim().toUpperCase(),
      quantity: Number.parseInt(draft.quantity, 10),
      unitPriceCents: Number.parseInt(draft.unitPriceCents, 10),
    });
    if (!parsed.success) {
      setValidationError(parsed.error.issues[0]?.message ?? "Please review the order fields.");
      return;
    }
    const createdOk = await onSubmitOrder(parsed.data);
    if (createdOk) {
      patchDraft({ customerEmail: "" });
    }
  };

  return (
    <form
      aria-label="Create order"
      onSubmit={(event) => {
        void handleSubmit(event);
      }}
      style={{ display: "grid", gap: "0.75rem", maxWidth: "28rem" }}
    >
      <OrderFormFields draft={draft} onPatch={patchDraft} />
      {validationError !== null ? (
        <p ref={alertRef} tabIndex={-1} role="alert" style={{ color: "#991b1b", margin: 0 }}>
          {validationError}
        </p>
      ) : null}
      <button type="submit" disabled={busy} style={{ padding: "0.55rem 1rem" }}>
        {busy ? "Submitting..." : "Create Order"}
      </button>
    </form>
  );
}
