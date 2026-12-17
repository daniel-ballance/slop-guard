import { describe, expect, it } from "vitest";
import { loadSettings } from "../../src/config/settings.ts";

describe("loadSettings environment validation", () => {
  it("parses defaults and optional URLs, keeps telemetry scrubbing locked ON, and rejects invalid values", () => {
    const defaults = loadSettings({});
    expect(defaults.port).toBe(8787);
    expect(defaults.scrubTelemetry).toBe(true);
    expect(defaults.otlpEndpoint).toBeUndefined();
    expect(defaults.fulfillmentBaseUrl).toBeUndefined();

    const custom = loadSettings({
      APP_PORT: "9000",
      APP_HOST: "0.0.0.0",
      APP_FULFILLMENT_URL: "http://127.0.0.1:9999",
      OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: "http://127.0.0.1:4318/v1/traces",
    });
    expect(custom.port).toBe(9000);
    expect(custom.host).toBe("0.0.0.0");
    expect(custom.scrubTelemetry).toBe(true);
    expect(custom.fulfillmentBaseUrl).toBe("http://127.0.0.1:9999");
    expect(custom.otlpEndpoint).toBe("http://127.0.0.1:4318/v1/traces");

    const blankOptional = loadSettings({ APP_FULFILLMENT_URL: "   " });
    expect(blankOptional.fulfillmentBaseUrl).toBeUndefined();
    expect(() => loadSettings({ APP_PORT: "99999" })).toThrow(/<=65535|65535/);
  });
});
