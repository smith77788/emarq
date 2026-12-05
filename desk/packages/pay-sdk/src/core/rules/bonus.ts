import type { MessageKey, Translate } from "../i18n/base.js";
import type { BonusTerms, WithdrawalBonus } from "../types.js";

export const PROMO_CODE_MAX_LENGTH = 64;

/** Why the server refuses a promo code (`BonusPreview.reason`, `PROMO_CODE_REJECTED` `details.reason`). */
export const BONUS_REJECT_REASONS = [
  "BONUS_CODE_NOT_FOUND",
  "BONUS_INACTIVE",
  "BONUS_EXPIRED",
  "USAGE_LIMIT_REACHED",
  "USER_LIMIT_REACHED",
  "FIRST_DEPOSIT_ONLY",
  "MIN_DEPOSIT_NOT_MET",
  "ACTIVE_BONUS_EXISTS",
  "SYSTEM_DISABLED",
] as const;

export type BonusRejectReason = (typeof BONUS_REJECT_REASONS)[number];

const REASONS: ReadonlySet<string> = new Set(BONUS_REJECT_REASONS);

export const isBonusRejectReason = (value: unknown): value is BonusRejectReason =>
  typeof value === "string" && REASONS.has(value);

/** The message for a refused code. A reason this SDK does not know reads as a plain refusal. */
export const promoReasonKey = (reason: string | null | undefined): MessageKey =>
  isBonusRejectReason(reason) ? (`promo.reason.${reason}` as MessageKey) : "promo.reason.UNKNOWN";

/** Codes are typed in capitals and without spaces, as the server stores them. */
export const normalizePromoCode = (raw: string): string =>
  raw.toUpperCase().replace(/\s+/g, "").slice(0, PROMO_CODE_MAX_LENGTH);

const positive = (value: string | null | undefined): number | null => {
  const num = value === null || value === undefined ? Number.NaN : Number(value);
  return Number.isFinite(num) && num > 0 ? num : null;
};

/** The deposit past which a capped `PERCENT` bonus stops growing: `maxBonusUsd / (value / 100)`. */
export const maxCountedDepositUsd = (terms: Pick<BonusTerms, "type" | "value" | "maxBonusUsd">): string | null => {
  if (terms.type !== "PERCENT") return null;
  const pct = positive(terms.value);
  const cap = positive(terms.maxBonusUsd);
  return pct !== null && cap !== null ? ((cap * 100) / pct).toFixed(2) : null;
};

/** A whole percent for progress: floored, so it never reads 100 before the server says done. */
export const wholePercent = (value: number): number => {
  if (!Number.isFinite(value) || value <= 0) return 0;
  return value >= 100 ? 100 : Math.floor(value);
};

/** When a withdrawal opens: at once, after the code's share of the trading volume, or after all of it. */
export type WithdrawalUnlockRule = "anytime" | "partial" | "full";

export const withdrawalUnlockRule = (pct: number): WithdrawalUnlockRule =>
  pct <= 0 ? "anytime" : pct >= 100 ? "full" : "partial";

/**
 * What a live bonus lets a withdrawal do: `burn-pending` waits for open positions to close,
 * `locked` waits for the trading volume, `consent` is open once the user agrees that the
 * withdrawal burns the rest of the bonus, `ready` has that consent.
 */
export type WithdrawBonusGate = "none" | "burn-pending" | "locked" | "consent" | "ready";

export const withdrawBonusGate = (
  bonus: WithdrawalBonus | null | undefined,
  consent: boolean,
): WithdrawBonusGate => {
  if (!bonus) return "none";
  if (bonus.status === "BURN_PENDING") return "burn-pending";
  if (!bonus.unlocked) return "locked";
  return consent ? "ready" : "consent";
};

/** `3 d 4 h`, `5 h 12 min`, `12 min`. */
export const formatDuration = (t: Translate, ms: number): string => {
  const total = Math.max(1, Math.ceil(ms / 60_000));
  const days = Math.floor(total / 1440);
  const hours = Math.floor((total % 1440) / 60);
  const minutes = total % 60;
  const parts =
    days > 0
      ? [t("duration.days", { count: days }), hours > 0 ? t("duration.hours", { count: hours }) : null]
      : hours > 0
        ? [t("duration.hours", { count: hours }), minutes > 0 ? t("duration.minutes", { count: minutes }) : null]
        : [t("duration.minutes", { count: minutes })];
  return parts.filter((part): part is string => part !== null).join(" ");
};
