import { describe, expect, it } from "vitest";
import { CATALOGS, LOCALES, createTranslator } from "../i18n/index.js";
import type { WithdrawalBonus } from "../types.js";
import {
  BONUS_REJECT_REASONS,
  PROMO_CODE_MAX_LENGTH,
  formatDuration,
  isBonusRejectReason,
  maxCountedDepositUsd,
  normalizePromoCode,
  promoReasonKey,
  wholePercent,
  withdrawBonusGate,
  withdrawalUnlockRule,
} from "./bonus.js";

const bonus = (overrides: Partial<WithdrawalBonus> = {}): WithdrawalBonus => ({
  status: "ACTIVE",
  bonusLeftUsd: "42.10",
  progressPct: 30,
  unlockPct: 10,
  unlocked: true,
  ...overrides,
});

describe("promo codes", () => {
  it("types codes in capitals, without spaces, within the length limit", () => {
    expect(normalizePromoCode(" welcome 50\t")).toBe("WELCOME50");
    expect(normalizePromoCode("x".repeat(100))).toHaveLength(PROMO_CODE_MAX_LENGTH);
    expect(normalizePromoCode("")).toBe("");
  });

  it("has a message in every locale for every reason and a fallback for unknown ones", () => {
    for (const reason of BONUS_REJECT_REASONS) {
      expect(isBonusRejectReason(reason)).toBe(true);
      const key = promoReasonKey(reason);
      expect(key).toBe(`promo.reason.${reason}`);
      for (const locale of LOCALES) expect(CATALOGS[locale][key]).toBeTruthy();
    }
    expect(isBonusRejectReason("SOMETHING_NEW")).toBe(false);
    expect(promoReasonKey("SOMETHING_NEW")).toBe("promo.reason.UNKNOWN");
    expect(promoReasonKey(null)).toBe("promo.reason.UNKNOWN");
  });

  it("finds the deposit past which a capped percent bonus stops growing", () => {
    expect(maxCountedDepositUsd({ type: "PERCENT", value: "50", maxBonusUsd: "100" })).toBe("200.00");
    expect(maxCountedDepositUsd({ type: "PERCENT", value: "30", maxBonusUsd: "100" })).toBe("333.33");
    expect(maxCountedDepositUsd({ type: "PERCENT", value: "50", maxBonusUsd: null })).toBeNull();
    expect(maxCountedDepositUsd({ type: "PERCENT", value: "0", maxBonusUsd: "100" })).toBeNull();
    expect(maxCountedDepositUsd({ type: "FIXED", value: "10", maxBonusUsd: "100" })).toBeNull();
  });
});

describe("bonus progress and withdrawals", () => {
  it("floors progress so it never reads 100 before it is", () => {
    expect(wholePercent(99.99)).toBe(99);
    expect(wholePercent(100)).toBe(100);
    expect(wholePercent(140)).toBe(100);
    expect(wholePercent(-3)).toBe(0);
    expect(wholePercent(Number.NaN)).toBe(0);
  });

  it("names when a withdrawal opens", () => {
    expect(withdrawalUnlockRule(0)).toBe("anytime");
    expect(withdrawalUnlockRule(10)).toBe("partial");
    expect(withdrawalUnlockRule(100)).toBe("full");
  });

  it("gates a withdrawal on the live bonus and the burn consent", () => {
    expect(withdrawBonusGate(null, false)).toBe("none");
    expect(withdrawBonusGate(bonus({ status: "BURN_PENDING", unlocked: false }), true)).toBe("burn-pending");
    expect(withdrawBonusGate(bonus({ unlocked: false }), true)).toBe("locked");
    expect(withdrawBonusGate(bonus(), false)).toBe("consent");
    expect(withdrawBonusGate(bonus(), true)).toBe("ready");
  });
});

describe("formatDuration", () => {
  const t = createTranslator("en");

  it("shows the two largest units, rounding up to the minute", () => {
    expect(formatDuration(t, (3 * 24 + 4) * 3_600_000 + 59_000)).toBe("3 d 4 h");
    expect(formatDuration(t, 72 * 3_600_000)).toBe("3 d");
    expect(formatDuration(t, (5 * 60 + 12) * 60_000)).toBe("5 h 12 min");
    expect(formatDuration(t, 61_000)).toBe("2 min");
    expect(formatDuration(t, 0)).toBe("1 min");
  });

  it("follows the locale", () => {
    expect(formatDuration(createTranslator("ru"), 26 * 3_600_000)).toBe("1 д 2 ч");
  });
});
