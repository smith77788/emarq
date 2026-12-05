import type { PayClient } from "../client.js";
import { isAbortError, toPayError, type PayError } from "../errors.js";
import { normalizePromoCode } from "../rules/bonus.js";
import { createStore } from "../store.js";
import type { BonusPreview, PayBonuses } from "../types.js";
import type { FlowStore } from "./deposit.js";

/**
 * `unavailable`: promo codes cannot be shown at all, because the backend predates them
 * (`GET /pay/bonuses` is `NOT_FOUND`) or its answer could not be read. The deposit form
 * works the same without them.
 */
export type PromoStatus = "idle" | "loading" | "ready" | "unavailable";

export type PromoPending = "preview" | "attach" | "detach";

export interface PromoFlowState {
  status: PromoStatus;
  bonuses: PayBonuses | null;
  /** The code field is open. */
  open: boolean;
  /** The typed code, in capitals. */
  code: string;
  pending: PromoPending | null;
  /** The last valid preview: the terms of the code being attached or just attached. */
  preview: BonusPreview | null;
  /** Why the last code was refused (`BONUS_REJECT_REASONS`, or a reason this SDK does not know). */
  reason: string | null;
  /** A request that failed for another cause: network, server, session. */
  error: PayError | null;
}

export interface PromoFlowActions {
  /** Loads the bonuses once; later calls do nothing. */
  start: () => void;
  open: () => void;
  close: () => void;
  setCode: (raw: string) => void;
  /** Previews the typed code, then attaches it when it is valid. */
  apply: () => Promise<void>;
  /** Takes the attached code off. */
  remove: () => Promise<void>;
  refresh: () => Promise<void>;
  destroy: () => void;
}

export type PromoFlow = FlowStore<PromoFlowState, PromoFlowActions>;

/**
 * What a promo block shows: nothing (`hidden`, promo codes are unavailable, still
 * loading, or off with no bonus running), a collapsed row, the code field, the attached
 * code with its terms, or the bonus already being traded through. A credited bonus is
 * shown even when new codes are off: it still runs, and a withdrawal still burns it.
 */
export type PromoView = "hidden" | "collapsed" | "editing" | "applied" | "active";

export const promoViewOf = (state: PromoFlowState): PromoView => {
  const bonuses = state.bonuses;
  if (state.status !== "ready" || !bonuses) return "hidden";
  if (bonuses.active) return "active";
  if (!bonuses.enabled) return "hidden";
  if (bonuses.attached) return "applied";
  return state.open ? "editing" : "collapsed";
};

const INITIAL: PromoFlowState = {
  status: "idle",
  bonuses: null,
  open: false,
  code: "",
  pending: null,
  preview: null,
  reason: null,
  error: null,
};

// Reasons after which the code field is the wrong thing to show: the bonuses are read again.
const STALE_REASONS: ReadonlySet<string> = new Set(["ACTIVE_BONUS_EXISTS", "SYSTEM_DISABLED"]);

export const createPromoFlow = (client: PayClient): PromoFlow => {
  const store = createStore<PromoFlowState>(INITIAL);
  const get = store.getSnapshot;
  const set = store.set;
  let loadController: AbortController | null = null;
  let unsubscribe: (() => void) | null = null;
  let started = false;
  let destroyed = false;
  let intent = 0;

  const load = (): Promise<void> => {
    loadController?.abort();
    const controller = new AbortController();
    loadController = controller;
    if (!get().bonuses) set({ status: "loading" });
    return client.getBonuses(controller.signal).then(
      (bonuses) => {
        if (destroyed || controller.signal.aborted) return;
        set({ status: "ready", bonuses });
      },
      (error: unknown) => {
        if (destroyed || controller.signal.aborted || isAbortError(error)) return;
        // A refresh that fails keeps what is on screen; a first load hides the block.
        if (!get().bonuses) set({ status: "unavailable" });
      },
    );
  };

  const fail = (error: unknown, scope: string) => {
    const payError = toPayError(error);
    set({ pending: null, error: payError });
    client.emit({ type: "error", code: payError.code, scope });
  };

  const refuse = (reason: string) => {
    set({ pending: null, preview: null, reason });
    if (STALE_REASONS.has(reason)) void load();
  };

  const actions: PromoFlowActions = {
    start: () => {
      if (started || destroyed) return;
      started = true;
      // A deposit credited turns the attached code into the bonus being traded through.
      unsubscribe = client.onEvent((event) => {
        if (event.type === "deposit.credited" && !destroyed) void load();
      });
      void load();
    },
    open: () => {
      if (!get().open) set({ open: true });
    },
    close: () => {
      if (get().pending) return;
      set({ open: false, reason: null, error: null });
    },
    setCode: (raw) => {
      if (get().pending) return;
      const code = normalizePromoCode(raw);
      if (code === get().code) return;
      set({ code, reason: null, error: null });
    },
    apply: async () => {
      const s = get();
      const code = s.code;
      if (!code || s.pending || !s.bonuses?.enabled || s.bonuses.active || s.bonuses.attached) return;
      const token = ++intent;
      set({ pending: "preview", preview: null, reason: null, error: null });
      try {
        const preview = await client.previewBonus(code);
        if (destroyed || token !== intent) return;
        if (!preview.valid) {
          refuse(preview.reason ?? "BONUS_CODE_NOT_FOUND");
          return;
        }
        set({ pending: "attach", preview });
        const bonuses = await client.attachBonus(preview.code || code);
        if (destroyed || token !== intent) return;
        set({ pending: null, bonuses, code: "", open: false });
      } catch (error) {
        if (destroyed || token !== intent || isAbortError(error)) return;
        const payError = toPayError(error);
        if (payError.code === "PROMO_CODE_REJECTED") refuse(payError.details.reason ?? "UNKNOWN");
        else fail(payError, "bonus.attach");
      }
    },
    remove: async () => {
      const s = get();
      if (s.pending || !s.bonuses?.attached) return;
      const token = ++intent;
      set({ pending: "detach", reason: null, error: null });
      try {
        const bonuses = await client.detachBonus();
        if (destroyed || token !== intent) return;
        // The field opens empty: someone who took a code off often has another one.
        set({ pending: null, bonuses, preview: null, code: "", open: true });
      } catch (error) {
        if (destroyed || token !== intent || isAbortError(error)) return;
        fail(error, "bonus.detach");
      }
    },
    refresh: () => (destroyed ? Promise.resolve() : load()),
    destroy: () => {
      if (destroyed) return;
      destroyed = true;
      loadController?.abort();
      unsubscribe?.();
      unsubscribe = null;
    },
  };

  return { getSnapshot: store.getSnapshot, subscribe: store.subscribe, actions };
};
