"use client";

import {
  forwardRef,
  useCallback,
  useId,
  useRef,
  type HTMLAttributes,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import type { Translate } from "../../core/i18n/index.js";
import { formatDecimal, formatPercentValue, formatUsd } from "../../core/money.js";
import {
  PROMO_CODE_MAX_LENGTH,
  formatDuration,
  maxCountedDepositUsd,
  wholePercent,
  withdrawBonusGate,
  withdrawalUnlockRule,
} from "../../core/rules/bonus.js";
import type { ActiveBonus, AttachedBonus, BonusPreview } from "../../core/types.js";
import * as ui from "../../ui/index.js";
import { usePayRoot, useWithdrawFlowStore } from "../context.js";
import { usePromoCode, type UsePromoCodeResult } from "../hooks/promo.js";
import { partProps, type PartStyleProps } from "../part.js";
import { classes } from "../../ui/part.js";

type DivProps = Omit<HTMLAttributes<HTMLDivElement>, "className" | "style" | "children"> & PartStyleProps;
type Classes = ReturnType<typeof classes>;

const GiftIcon = ({ className }: { className?: string }) => (
  <svg width={16} height={16} viewBox="0 0 16 16" fill="none" aria-hidden="true" className={className}>
    <path
      d="M2.5 7.5h11v6a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-6ZM1.5 5a1 1 0 0 1 1-1h11a1 1 0 0 1 1 1v2.5h-13V5ZM8 4v10.5M8 4S7 1.5 5.25 1.5a1.25 1.25 0 0 0 0 2.5H8Zm0 0s1-2.5 2.75-2.5a1.25 1.25 0 0 1 0 2.5H8Z"
      stroke="currentColor"
      strokeWidth="1.3"
      strokeLinejoin="round"
    />
  </svg>
);

const positive = (value: string | null | undefined): boolean => value !== null && value !== undefined && Number(value) > 0;

const remainingMs = (iso: string | null, now: number): number | null => {
  if (!iso) return null;
  const at = /^\d+$/.test(iso) ? Number(iso) : Date.parse(iso);
  return Number.isFinite(at) && at > now ? at - now : null;
};

const Progress = ({ c, value, max = 100, label }: { c: Classes; value: number; max?: number; label: string }) => {
  const share = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
  return (
    <div
      className={c("bonus-progress")}
      data-binodex-pay="bonus-progress"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={max}
      aria-valuenow={Math.min(value, max)}
    >
      <span className={c("bonus-progress-bar")} style={{ width: `${share}%` }} />
    </div>
  );
};

const headlineOf = (t: Translate, bonus: AttachedBonus, intl: string): string | null => {
  if (!positive(bonus.value)) return null;
  if (bonus.type === "FIXED") return t("promo.headlineFixed", { amount: formatUsd(bonus.value) });
  const pct = formatPercentValue(bonus.value, intl);
  return positive(bonus.maxBonusUsd)
    ? t("promo.headlinePercentCap", { pct, max: formatUsd(bonus.maxBonusUsd) })
    : t("promo.headlinePercent", { pct });
};

const rulesOf = (t: Translate, bonus: AttachedBonus, preview: BonusPreview | null, intl: string): string[] => {
  const rules: string[] = [];
  const wager = positive(bonus.wagerMultiplier);
  if (wager) {
    const multiplier = formatDecimal(bonus.wagerMultiplier, intl, { maximumFractionDigits: 2 });
    rules.push(
      bonus.durationHours !== null && bonus.durationHours > 0
        ? t("promo.wager", { multiplier, duration: formatDuration(t, bonus.durationHours * 3_600_000) })
        : t("promo.wagerNoDeadline", { multiplier }),
    );
  }
  const unlock = withdrawalUnlockRule(bonus.withdrawalUnlockPct);
  if (unlock === "anytime" || !wager) rules.push(t("promo.unlockAnytime"));
  else if (unlock === "partial") rules.push(t("promo.unlockPartial", { pct: wholePercent(bonus.withdrawalUnlockPct) }));
  else rules.push(t("promo.unlockFull"));
  rules.push(t("promo.burn"));
  if (preview?.bonus?.firstDepositOnly && preview.code === bonus.code) rules.push(t("promo.firstDepositOnly"));
  return rules;
};

const AppliedCard = ({ c, promo, now }: { c: Classes; promo: UsePromoCodeResult; now: number }) => {
  const root = usePayRoot("<Pay.PromoCode>");
  const { t, intl } = root;
  const bonus = promo.attached;
  if (!bonus) return null;
  const headline = headlineOf(t, bonus, intl);
  const maxCounted = maxCountedDepositUsd(bonus);
  const left = remainingMs(bonus.codeExpiresAt, now);
  const terms: [string, string, string][] = [];
  if (positive(bonus.minDepositUsd)) terms.push(["min", t("promo.minDeposit"), formatUsd(bonus.minDepositUsd)]);
  if (maxCounted !== null) terms.push(["max", t("promo.maxDeposit"), formatUsd(maxCounted)]);
  if (left !== null) terms.push(["expires", t("promo.expiresIn"), formatDuration(t, left)]);
  const busy = promo.pending !== null;
  return (
    <div className={c("promo-card")} data-binodex-pay="promo-card">
      <div className={c("promo-card-head")}>
        <span className={c("promo-code")} data-binodex-pay="promo-code" dir="ltr">
          {bonus.code}
        </span>
        <span className={c("promo-badge")} data-binodex-pay="promo-badge">
          <ui.icons.CheckIcon size={10} />
          {t("promo.applied")}
        </span>
      </div>
      {bonus.title && bonus.title !== bonus.code ? <p className={c("promo-title")}>{bonus.title}</p> : null}
      {headline ? (
        <p className={c("promo-headline")} data-binodex-pay="promo-headline">
          {headline}
        </p>
      ) : null}
      {terms.length > 0 ? (
        <dl className={c("promo-terms")} data-binodex-pay="promo-terms">
          {terms.map(([key, label, value]) => (
            <div key={key} className={c("promo-term")} data-term={key}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      <ul className={c("promo-rules")} data-binodex-pay="promo-rules">
        {rulesOf(t, bonus, promo.preview, intl).map((rule) => (
          <li key={rule}>{rule}</li>
        ))}
      </ul>
      <button
        type="button"
        className={c("promo-remove")}
        data-binodex-pay="promo-remove"
        disabled={busy}
        aria-busy={promo.pending === "detach" || undefined}
        onClick={() => void promo.remove()}
      >
        {t("promo.remove")}
      </button>
      {promo.errorText ? (
        <p role="alert" className={c("promo-message")} data-binodex-pay="promo-message" data-error={promo.error?.code}>
          {promo.errorText}
        </p>
      ) : null}
    </div>
  );
};

const ActiveLine = ({ c, bonus, now }: { c: Classes; bonus: ActiveBonus; now: number }) => {
  const { t } = usePayRoot("<Pay.PromoCode>");
  const pct = wholePercent(bonus.progressPct);
  const burning = bonus.status === "BURN_PENDING";
  const left = burning ? null : remainingMs(bonus.expiresAt, now);
  const notes = burning
    ? [t("promo.activeBurnPending")]
    : [
        bonus.wageredUsd !== null && bonus.goalUsd !== null
          ? t("promo.activeProgress", { wagered: formatUsd(bonus.wageredUsd), goal: formatUsd(bonus.goalUsd) })
          : null,
        left !== null ? t("promo.activeLeft", { duration: formatDuration(t, left) }) : null,
      ].filter((note): note is string => note !== null);
  const title = t("promo.activeTitle", { code: bonus.code });
  return (
    <div className={c("promo-active")} data-binodex-pay="promo-active" data-status={bonus.status}>
      <div className={c("promo-active-head")}>
        <GiftIcon className={c("promo-icon")} />
        <span className={c("promo-active-title")}>{title}</span>
        <span className={c("promo-active-pct")}>{pct}%</span>
      </div>
      <Progress c={c} value={pct} label={title} />
      {notes.length > 0 ? <p className={c("promo-active-note")}>{notes.join(" · ")}</p> : null}
    </div>
  );
};

export type PromoCodeProps = DivProps;

/**
 * The promo code of a deposit: a collapsed «Have a promo code?» row, the code field,
 * the attached code with its terms, or the progress of the bonus already credited.
 * Renders nothing when promo codes are off or the backend does not know them.
 */
export const PromoCode = forwardRef<HTMLDivElement, PromoCodeProps>(function PromoCode(
  { className, style, unstyled, ...rest },
  ref,
) {
  const root = usePayRoot("<Pay.PromoCode>");
  const promo = usePromoCode();
  const inputId = useId();
  const messageId = useId();
  const focusInput = useRef(false);
  const inputRef = useCallback((node: HTMLInputElement | null) => {
    if (node && focusInput.current) {
      focusInput.current = false;
      node.focus();
    }
  }, []);
  if (!root.open || promo.view === "hidden") return null;
  const c = classes(unstyled ?? root.unstyled);
  const { t } = root;
  const now = root.client.clock.now();
  const busy = promo.pending !== null;
  let body: ReactNode = null;
  switch (promo.view) {
    case "collapsed":
      body = (
        <button
          type="button"
          className={c("promo-toggle")}
          data-binodex-pay="promo-toggle"
          aria-expanded={false}
          onClick={() => {
            focusInput.current = true;
            promo.open();
          }}
        >
          <GiftIcon className={c("promo-icon")} />
          <span>{t("promo.toggle")}</span>
        </button>
      );
      break;
    case "editing": {
      const message = promo.reasonText ?? promo.errorText;
      const submit = () => {
        if (promo.code && !busy) void promo.apply();
      };
      body = (
        <div className={c("promo-form")} data-binodex-pay="promo-form">
          <div className={c("promo-form-head")}>
            <label className={c("promo-label")} htmlFor={inputId}>
              {t("promo.label")}
            </label>
            <button
              type="button"
              className={c("promo-hide")}
              data-binodex-pay="promo-hide"
              aria-label={t("promo.hide")}
              disabled={busy}
              onClick={promo.close}
            >
              <ui.icons.CloseIcon size={10} />
            </button>
          </div>
          <div className={c("promo-row")}>
            <input
              ref={inputRef}
              id={inputId}
              type="text"
              className={c("promo-input")}
              data-binodex-pay="promo-input"
              dir="ltr"
              value={promo.code}
              placeholder={t("promo.placeholder")}
              maxLength={PROMO_CODE_MAX_LENGTH}
              autoComplete="off"
              autoCapitalize="characters"
              spellCheck={false}
              enterKeyHint="go"
              readOnly={busy}
              aria-invalid={promo.reason !== null || undefined}
              aria-describedby={message ? messageId : undefined}
              onChange={(event) => promo.setCode(event.target.value)}
              onKeyDown={(event: KeyboardEvent<HTMLInputElement>) => {
                if (event.key !== "Enter") return;
                event.preventDefault();
                submit();
              }}
            />
            <button
              type="button"
              className={c("promo-apply")}
              data-binodex-pay="promo-apply"
              disabled={!promo.code || busy}
              aria-busy={busy || undefined}
              onClick={submit}
            >
              {busy ? t("promo.checking") : t("promo.apply")}
            </button>
          </div>
          {message ? (
            <p
              id={messageId}
              role="alert"
              className={c("promo-message")}
              data-binodex-pay="promo-message"
              data-reason={promo.reason ?? undefined}
              data-error={promo.reason === null ? promo.error?.code : undefined}
            >
              {message}
            </p>
          ) : null}
        </div>
      );
      break;
    }
    case "applied":
      body = <AppliedCard c={c} promo={promo} now={now} />;
      break;
    case "active":
      body = promo.active ? <ActiveLine c={c} bonus={promo.active} now={now} /> : null;
      break;
  }
  return (
    <div
      {...rest}
      ref={ref}
      {...partProps("promo", { className, style, unstyled }, root.unstyled)}
      data-view={promo.view}
      data-pending={promo.pending ?? undefined}
    >
      {body}
    </div>
  );
});

export type WithdrawBonusProps = DivProps;

/**
 * What a live promo bonus means for this withdrawal: locked until the trading volume is
 * reached, waiting for open positions to close, or open once the user agrees that it burns
 * the rest of the bonus (a required checkbox; the submit button waits for it).
 */
export const WithdrawBonus = forwardRef<HTMLDivElement, WithdrawBonusProps>(function WithdrawBonus(
  { className, style, unstyled, ...rest },
  ref,
) {
  const { root, flow, state } = useWithdrawFlowStore("<Pay.WithdrawBonus>");
  if (!root.open || !flow || !state) return null;
  if (state.step === "loading" || state.step === "error" || state.step === "status") return null;
  const bonus = state.bonus;
  const gate = withdrawBonusGate(bonus, state.burnConsent);
  if (!bonus || gate === "none") return null;
  const c = classes(unstyled ?? root.unstyled);
  const { t } = root;
  let body: ReactNode;
  if (gate === "burn-pending") {
    body = (
      <>
        <p className={c("withdraw-bonus-title")}>{t("withdrawBonus.pendingTitle")}</p>
        <p className={c("withdraw-bonus-text")}>{t("withdrawBonus.pendingBody")}</p>
      </>
    );
  } else if (gate === "locked") {
    const unlock = wholePercent(bonus.unlockPct);
    const progress = wholePercent(bonus.progressPct);
    const partial = withdrawalUnlockRule(bonus.unlockPct) === "partial";
    const meta = t("withdrawBonus.progress", { progress, unlock: partial ? unlock : 100 });
    body = (
      <>
        <p className={c("withdraw-bonus-title")}>{t("withdrawBonus.lockedTitle")}</p>
        <p className={c("withdraw-bonus-text")}>
          {partial ? t("withdrawBonus.lockedPartial", { unlock }) : t("withdrawBonus.lockedFull")}
        </p>
        <Progress c={c} value={progress} max={partial ? unlock : 100} label={meta} />
        <p className={c("withdraw-bonus-meta")}>{meta}</p>
      </>
    );
  } else {
    body = (
      <>
        <p className={c("withdraw-bonus-title")}>{t("withdrawBonus.burnTitle")}</p>
        <p className={c("withdraw-bonus-text")}>
          {positive(bonus.bonusLeftUsd)
            ? t("withdrawBonus.burnBody", { amount: formatUsd(bonus.bonusLeftUsd) })
            : t("withdrawBonus.burnBodyGeneric")}
        </p>
        <label className={c("withdraw-bonus-consent")}>
          <input
            type="checkbox"
            className={c("checkbox")}
            data-binodex-pay="burn-consent"
            checked={state.burnConsent}
            disabled={state.step === "submitting"}
            required
            onChange={(event) => flow.actions.setBurnConsent(event.target.checked)}
          />
          <span>{t("withdrawBonus.consent")}</span>
        </label>
      </>
    );
  }
  return (
    <div
      role={gate === "locked" || gate === "burn-pending" ? "note" : undefined}
      {...rest}
      ref={ref}
      {...partProps("withdraw-bonus", { className, style, unstyled }, root.unstyled)}
      data-gate={gate}
      data-status={bonus.status}
    >
      {body}
    </div>
  );
});
