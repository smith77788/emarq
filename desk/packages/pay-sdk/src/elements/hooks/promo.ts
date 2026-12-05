"use client";

import { useEffect, useMemo } from "react";
import type { PayError } from "../../core/errors.js";
import {
  promoViewOf,
  type PromoFlowActions,
  type PromoFlowState,
  type PromoPending,
  type PromoView,
} from "../../core/flows/promo.js";
import { errorMessage } from "../../core/i18n/index.js";
import { promoReasonKey } from "../../core/rules/bonus.js";
import type { ReadableStore } from "../../core/store.js";
import type { ActiveBonus, AttachedBonus, BonusPreview } from "../../core/types.js";
import { usePayRoot, useStoreValue } from "../context.js";

export interface UsePromoCodeResult {
  /** What to show; `hidden` while loading, on a backend without promo codes, when they are off, or in withdraw mode. */
  view: PromoView;
  /** Promo codes are on for this user. */
  enabled: boolean;
  /** The code waiting for the next deposit. */
  attached: AttachedBonus | null;
  /** The bonus credited and being traded through. */
  active: ActiveBonus | null;
  /** The terms of the code checked last, with `firstDepositOnly`. */
  preview: BonusPreview | null;
  /** The typed code, in capitals. */
  code: string;
  pending: PromoPending | null;
  /** Why the code was refused (`BONUS_REJECT_REASONS`, or a reason this SDK does not know). */
  reason: string | null;
  reasonText: string | null;
  /** A request that failed for another cause. */
  error: PayError | null;
  errorText: string | null;
  open: () => void;
  close: () => void;
  setCode: (raw: string) => void;
  /** Checks the typed code, then attaches it to the next deposit. */
  apply: () => Promise<void>;
  /** Takes the attached code off. */
  remove: () => Promise<void>;
  refresh: () => Promise<void>;
}

const IDLE_STATE: PromoFlowState = {
  status: "idle",
  bonuses: null,
  open: false,
  code: "",
  pending: null,
  preview: null,
  reason: null,
  error: null,
};

const IDLE_STORE: ReadableStore<PromoFlowState> = {
  getSnapshot: () => IDLE_STATE,
  subscribe: () => () => undefined,
};

const done = (): Promise<void> => Promise.resolve();

const IDLE_ACTIONS: Omit<PromoFlowActions, "start" | "destroy"> = {
  open: () => undefined,
  close: () => undefined,
  setCode: () => undefined,
  apply: done,
  remove: done,
  refresh: done,
};

/**
 * Promo codes of the deposit form: the state of `<Pay.PromoCode>` for a layout of your own.
 * Mounting it loads the user's bonuses once per opened form.
 */
export function usePromoCode(): UsePromoCodeResult {
  const root = usePayRoot("usePromoCode()");
  const promo = root.promo;
  const state = useStoreValue(promo ?? IDLE_STORE);
  useEffect(() => {
    if (root.open) promo?.actions.start();
  }, [promo, root.open]);
  const actions = promo?.actions ?? IDLE_ACTIONS;
  const { t, locale } = root;
  const { reason, error } = state;
  const reasonText = useMemo(() => (reason === null ? null : t(promoReasonKey(reason))), [t, reason]);
  const errorText = useMemo(() => (error === null ? null : errorMessage(t, error, locale)), [t, locale, error]);
  return {
    view: promoViewOf(state),
    enabled: state.bonuses?.enabled ?? false,
    attached: state.bonuses?.attached ?? null,
    active: state.bonuses?.active ?? null,
    preview: state.preview,
    code: state.code,
    pending: state.pending,
    reason,
    reasonText,
    error,
    errorText,
    open: actions.open,
    close: actions.close,
    setCode: actions.setCode,
    apply: actions.apply,
    remove: actions.remove,
    refresh: actions.refresh,
  };
}
