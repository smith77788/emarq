import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  activeBonus,
  attachedBonus,
  bonusPreview,
  bonuses,
  createFakeFetch,
  json,
  payError,
  sessionSpy,
  type FakeReply,
  type FakeRequest,
} from "../../../test/pay-api.js";
import { createPayClient } from "../client.js";
import type { PayEvent } from "../events.js";
import { createPromoFlow, promoViewOf, type PromoFlowState } from "./promo.js";

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

const setup = (handler: (request: FakeRequest) => FakeReply | undefined) => {
  const api = createFakeFetch(handler);
  const events: PayEvent[] = [];
  const client = createPayClient({
    mode: "deposit",
    createSession: sessionSpy(),
    fetch: api.fetch,
    onEvent: (event) => events.push(event),
  });
  const flow = createPromoFlow(client);
  return { api, client, flow, events };
};

const settle = () => vi.advanceTimersByTimeAsync(0);

describe("promo flow", () => {
  it("loads nothing until started, then loads once", async () => {
    const { api, flow } = setup((request) =>
      request.path === "/broker/pay/bonuses" ? json(200, bonuses()) : undefined,
    );
    await settle();
    expect(api.calls("/broker/pay/bonuses")).toHaveLength(0);
    expect(promoViewOf(flow.getSnapshot())).toBe("hidden");
    flow.actions.start();
    expect(flow.getSnapshot().status).toBe("loading");
    flow.actions.start();
    await settle();
    expect(api.calls("/broker/pay/bonuses")).toHaveLength(1);
    expect(flow.getSnapshot()).toMatchObject({ status: "ready", bonuses: { enabled: true } });
    expect(promoViewOf(flow.getSnapshot())).toBe("collapsed");
  });

  it("previews a typed code, attaches it and closes the field", async () => {
    let attached = false;
    const { api, flow } = setup((request) => {
      switch (`${request.method} ${request.path}`) {
        case "GET /broker/pay/bonuses":
          return json(200, bonuses(attached ? { attached: attachedBonus() } : {}));
        case "POST /broker/pay/bonuses/preview":
          return json(200, bonusPreview());
        case "POST /broker/pay/bonuses/attach":
          attached = true;
          return json(200, bonuses({ attached: attachedBonus() }));
        default:
          return undefined;
      }
    });
    flow.actions.start();
    await settle();
    flow.actions.open();
    expect(promoViewOf(flow.getSnapshot())).toBe("editing");
    flow.actions.setCode(" welcome50 ");
    expect(flow.getSnapshot().code).toBe("WELCOME50");
    const applying = flow.actions.apply();
    expect(flow.getSnapshot().pending).toBe("preview");
    await applying;
    expect(api.calls("/broker/pay/bonuses/preview")[0]?.body).toEqual({ code: "WELCOME50" });
    expect(api.calls("/broker/pay/bonuses/attach", "POST")[0]?.body).toEqual({ code: "WELCOME50" });
    const state = flow.getSnapshot();
    expect(state).toMatchObject({ pending: null, code: "", open: false, reason: null, error: null });
    expect(state.preview?.bonus?.code).toBe("WELCOME50");
    expect(promoViewOf(state)).toBe("applied");
  });

  it("shows the reason of a refused preview and keeps the code to fix", async () => {
    const { api, flow } = setup((request) => {
      if (request.path === "/broker/pay/bonuses") return json(200, bonuses());
      if (request.path === "/broker/pay/bonuses/preview") {
        return json(200, bonusPreview({ valid: false, reason: "USER_LIMIT_REACHED", bonus: null }));
      }
      return undefined;
    });
    flow.actions.start();
    await settle();
    flow.actions.open();
    flow.actions.setCode("USED");
    await flow.actions.apply();
    expect(api.calls("/broker/pay/bonuses/attach")).toHaveLength(0);
    expect(flow.getSnapshot()).toMatchObject({ pending: null, code: "USED", open: true, reason: "USER_LIMIT_REACHED" });
    flow.actions.setCode("USED2");
    expect(flow.getSnapshot().reason).toBeNull();
  });

  it("reads PROMO_CODE_REJECTED on attach as a refusal and reloads when a bonus is already live", async () => {
    let live = false;
    const { api, flow, events } = setup((request) => {
      switch (`${request.method} ${request.path}`) {
        case "GET /broker/pay/bonuses":
          return json(200, bonuses(live ? { active: activeBonus() } : {}));
        case "POST /broker/pay/bonuses/preview":
          return json(200, bonusPreview());
        case "POST /broker/pay/bonuses/attach":
          live = true;
          return payError(409, "PROMO_CODE_REJECTED", { reason: "ACTIVE_BONUS_EXISTS" });
        default:
          return undefined;
      }
    });
    flow.actions.start();
    await settle();
    flow.actions.open();
    flow.actions.setCode("WELCOME50");
    await flow.actions.apply();
    expect(flow.getSnapshot()).toMatchObject({ reason: "ACTIVE_BONUS_EXISTS", preview: null, error: null });
    await settle();
    expect(api.calls("/broker/pay/bonuses")).toHaveLength(2);
    expect(promoViewOf(flow.getSnapshot())).toBe("active");
    expect(events.filter((event) => event.type === "error")).toEqual([]);
  });

  it("keeps other failures apart from refusals and reports them", async () => {
    const { flow, events } = setup((request) => {
      if (request.path === "/broker/pay/bonuses") return json(200, bonuses());
      if (request.path === "/broker/pay/bonuses/preview") return payError(500, "INTERNAL_ERROR");
      return undefined;
    });
    flow.actions.start();
    await settle();
    flow.actions.open();
    flow.actions.setCode("WELCOME50");
    await flow.actions.apply();
    expect(flow.getSnapshot()).toMatchObject({ reason: null, pending: null, error: { code: "INTERNAL_ERROR" } });
    expect(events).toContainEqual(expect.objectContaining({ type: "error", code: "INTERNAL_ERROR", scope: "bonus.attach" }));
    flow.actions.close();
    expect(flow.getSnapshot()).toMatchObject({ open: false, error: null });
  });

  it("removes the attached code and opens the field for another one", async () => {
    const { api, flow } = setup((request) => {
      if (request.method === "GET" && request.path === "/broker/pay/bonuses") {
        return json(200, bonuses({ attached: attachedBonus() }));
      }
      if (request.method === "DELETE" && request.path === "/broker/pay/bonuses/attach") return json(200, bonuses());
      return undefined;
    });
    flow.actions.start();
    await settle();
    expect(promoViewOf(flow.getSnapshot())).toBe("applied");
    await flow.actions.apply();
    expect(api.calls("/broker/pay/bonuses/preview")).toHaveLength(0);
    const removing = flow.actions.remove();
    expect(flow.getSnapshot().pending).toBe("detach");
    flow.actions.close();
    expect(flow.getSnapshot().open).toBe(false);
    await removing;
    expect(api.calls("/broker/pay/bonuses/attach", "DELETE")).toHaveLength(1);
    expect(flow.getSnapshot()).toMatchObject({ pending: null, open: true, code: "" });
    expect(promoViewOf(flow.getSnapshot())).toBe("editing");
  });

  it("hides on a backend without promo codes and when they are off", async () => {
    const old = setup(() => undefined);
    old.flow.actions.start();
    await settle();
    expect(old.flow.getSnapshot().status).toBe("unavailable");
    expect(promoViewOf(old.flow.getSnapshot())).toBe("hidden");
    expect(old.events.filter((event) => event.type === "error")).toEqual([]);
    expect(old.client.state.getSnapshot().status).toBe("ready");

    const off = setup((request) =>
      request.path === "/broker/pay/bonuses" ? json(200, bonuses({ enabled: false })) : undefined,
    );
    off.flow.actions.start();
    await settle();
    expect(off.flow.getSnapshot().status).toBe("ready");
    expect(promoViewOf(off.flow.getSnapshot())).toBe("hidden");

    // A credited bonus still runs when new codes are switched off: it stays on screen.
    const running = setup((request) =>
      request.path === "/broker/pay/bonuses" ? json(200, bonuses({ enabled: false, active: activeBonus() })) : undefined,
    );
    running.flow.actions.start();
    await settle();
    expect(promoViewOf(running.flow.getSnapshot())).toBe("active");
    off.flow.actions.open();
    off.flow.actions.setCode("WELCOME50");
    await off.flow.actions.apply();
    expect(off.api.calls("/broker/pay/bonuses/preview")).toHaveLength(0);
  });

  it("reloads after a credited deposit and keeps what it shows when a reload fails", async () => {
    let calls = 0;
    const { client, flow } = setup((request) => {
      if (request.path !== "/broker/pay/bonuses") return undefined;
      calls += 1;
      if (calls === 1) return json(200, bonuses({ attached: attachedBonus() }));
      if (calls === 2) return json(200, bonuses({ active: activeBonus() }));
      return payError(500, "INTERNAL_ERROR");
    });
    flow.actions.start();
    await settle();
    client.emit({
      type: "deposit.credited",
      paymentId: 1,
      amountUsd: "100.00",
      depositSource: "crypto",
      creditedAt: Date.now(),
    });
    await settle();
    expect(calls).toBe(2);
    expect(promoViewOf(flow.getSnapshot())).toBe("active");
    await flow.actions.refresh();
    expect(calls).toBe(3);
    expect(flow.getSnapshot()).toMatchObject({ status: "ready", bonuses: { active: { code: "WELCOME50" } } });
  });

  it("ignores answers that land after destroy", async () => {
    let release: (() => void) | null = null;
    const { flow } = setup((request) =>
      request.path === "/broker/pay/bonuses"
        ? new Promise<Response>((resolve) => {
            release = () => resolve(json(200, bonuses()));
          })
        : undefined,
    );
    flow.actions.start();
    await settle();
    flow.actions.destroy();
    (release as (() => void) | null)?.();
    await settle();
    const state: PromoFlowState = flow.getSnapshot();
    expect(state.status).toBe("loading");
    expect(state.bonuses).toBeNull();
  });
});
