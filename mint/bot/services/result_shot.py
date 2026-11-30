"""Генератор скрина платформы Binodex «Trade History» для результат-пушей (ТЗ ШЕФ 19.11).

ПИКСЕЛЬ-В-ПИКСЕЛЬ копия ПОЛНОГО интерфейса платформы Binodex (топбар + лого + BTC-пилюля +
левый сайдбар + панель Trade History с разделителем-датой). Всё ВЫТАЩЕНО с живой платформы
binodex.app 19.11.2026: цвета (computed), иконки (их sprite), флаги/лого/BTC (их /img), шрифт
Gilroy (их woff2), и детали — радиальное свечение у циферблата + КЛИП верхушек цифр
(_value: line-height 11px + overflow hidden + padding/margin, как на платформе).

Данные: разная пара/серия ежедневно (seeded), МАРТИНГЕЙЛ (лоссы −100% + доборы), ИТОГ ВСЕГДА ПЛЮС $100+.
НЕ MINT-канон — выглядит как платформа Binodex. Бренд MINT — в капшне/кнопке пуша.
Рендер: HTML+inline-SVG → chromium headless (playwright), device_scale_factor=2.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

# ── Геометрия ─────────────────────────────────────────────────────────────
W = 806
SIDEBAR = 61
_A = Path(__file__).resolve().parents[1] / "assets"
_FLAGS_DIR = _A / "binflags"
_FONTS = _A / "binfonts"
_BINUI = _A / "binui"

# ── Палитра Binodex (вытащена, computed styles) ───────────────────────────
C_PANEL = "#232A3B"
C_CARD = "#1E2535"
C_FOOT = "#232A3B"
C_INK = "#FFFFFF"
C_LABEL = "#94ABCE"
C_GREEN = "#80F6BC"
C_RED = "#F47272"
C_DATE = "#8AD0C5"
C_BORDER = "rgba(255,255,255,.1)"


def _font_face() -> str:
    w = {400: "Gilroy-Regular", 500: "Gilroy-Medium", 600: "Gilroy-SemiBold", 700: "Gilroy-Bold"}
    return "\n".join(
        f"@font-face{{font-family:'Gilroy';font-style:normal;font-weight:{wt};font-display:block;"
        f"src:url('file://{(_FONTS / f'{n}.woff2').as_posix()}') format('woff2');}}"
        for wt, n in w.items())


PAIRS = [("USD", "CHF"), ("EUR", "USD"), ("GBP", "USD"), ("USD", "JPY"),
         ("AUD", "USD"), ("USD", "CAD"), ("EUR", "JPY"), ("NZD", "USD"),
         ("GBP", "JPY"), ("EUR", "GBP")]

# ── Иконки карточки/футера (sprite trade-ui-*) ────────────────────────────
_ICONS: dict[str, tuple[str, str]] = {
    "arrow": ("0 0 16 16", '<path d="M4 12L12 4M12 10V4H6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'),
    "shield": ("0 0 20 20", '<path opacity=".5" d="M2.5 8.68055C2.5 6.01589 2.5 4.68357 2.8146 4.23534C3.12919 3.78712 4.38194 3.3583 6.88743 2.50066L7.36477 2.33726C8.67082 1.8902 9.32384 1.66667 10 1.66667C10.6762 1.66667 11.3292 1.8902 12.6352 2.33726L13.1126 2.50066C15.6181 3.3583 16.8708 3.78712 17.1854 4.23534C17.5 4.68357 17.5 6.01589 17.5 8.68055V9.9928C17.5 14.6912 13.9675 16.9712 11.7512 17.9394C11.15 18.202 10.8494 18.3333 10 18.3333C9.15062 18.3333 8.85001 18.202 8.2488 17.9394C6.03247 16.9712 2.5 14.6912 2.5 9.9928V8.68055Z" fill="currentColor"/><path d="M11.6667 7.5C11.6667 8.42047 10.9205 9.16667 10 9.16667C9.07953 9.16667 8.33333 8.42047 8.33333 7.5C8.33333 6.57953 9.07953 5.83333 10 5.83333C10.9205 5.83333 11.6667 6.57953 11.6667 7.5Z" fill="currentColor"/><path d="M10 14.1667C13.3333 14.1667 13.3333 13.4205 13.3333 12.5C13.3333 11.5795 11.8409 10.8333 10 10.8333C8.15905 10.8333 6.66667 11.5795 6.66667 12.5C6.66667 13.4205 6.66667 14.1667 10 14.1667Z" fill="currentColor"/>'),
    "external": ("0 0 16 16", '<path d="M8.66667 7.33333L14.6667 1.33333M14.6667 4.89583V1.33333H11.1042" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M14.6667 8C14.6667 11.1427 14.6667 12.714 13.6904 13.6904C12.714 14.6667 11.1427 14.6667 8 14.6667C4.8573 14.6667 3.28595 14.6667 2.30964 13.6904C1.33333 12.714 1.33333 11.1427 1.33333 8C1.33333 4.8573 1.33333 3.28595 2.30964 2.30964C3.28595 1.33333 4.8573 1.33333 8 1.33333" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>'),
    "clock": ("0 0 16 16", '<path opacity=".5" d="M8 14.6667C11.6819 14.6667 14.6667 11.6819 14.6667 8C14.6667 4.3181 11.6819 1.33333 8 1.33333C4.3181 1.33333 1.33333 4.3181 1.33333 8C1.33333 11.6819 4.3181 14.6667 8 14.6667Z" fill="currentColor"/><path fill-rule="evenodd" clip-rule="evenodd" d="M8 4.83333C8.27614 4.83333 8.5 5.05719 8.5 5.33333V7.79289L10.0202 9.31311C10.2155 9.50838 10.2155 9.82496 10.0202 10.0202C9.82496 10.2155 9.50838 10.2155 9.31311 10.0202L7.64645 8.35355C7.55268 8.25979 7.5 8.13261 7.5 8V5.33333C7.5 5.05719 7.72386 4.83333 8 4.83333Z" fill="currentColor"/>'),
    "flag": ("0 0 16 16", '<path opacity=".5" fill-rule="evenodd" clip-rule="evenodd" d="M4.33333 1.16667C4.33333 0.890524 4.10948 0.666667 3.83333 0.666667C3.55719 0.666667 3.33333 0.890524 3.33333 1.16667V14.5C3.33333 14.7761 3.55719 15 3.83333 15C4.10948 15 4.33333 14.7761 4.33333 14.5V9.06667V2.4V1.16667Z" fill="currentColor"/><path d="M9.03881 2.58222L8.76329 2.47201C7.7214 2.05526 6.5808 1.95053 5.48045 2.1706L4.33333 2.40003V9.06669L5.48045 8.83727C6.5808 8.6172 7.7214 8.72192 8.76329 9.13868C9.89232 9.59029 11.135 9.67462 12.3146 9.3797L12.3814 9.36301C12.7721 9.26533 12.9574 8.81796 12.7502 8.47261L11.7098 6.73855C11.4821 6.35911 11.3683 6.1694 11.3413 5.96303C11.33 5.87695 11.33 5.78977 11.3413 5.70369C11.3683 5.49733 11.4821 5.30761 11.7098 4.92817L12.5621 3.50757C12.7852 3.13576 12.4474 2.67984 12.0268 2.785C11.0342 3.03314 9.98872 2.96218 9.03881 2.58222Z" fill="currentColor"/>'),
    "stopwatch": ("0 0 16 16", '<path opacity=".5" d="M8 15.3333C11.3137 15.3333 14 12.647 14 9.33333C14 6.01962 11.3137 3.33333 8 3.33333C4.68629 3.33333 2 6.01962 2 9.33333C2 12.647 4.68629 15.3333 8 15.3333Z" fill="currentColor"/><path d="M8 6.16667C8.27614 6.16667 8.5 6.39052 8.5 6.66667V9.33333C8.5 9.60948 8.27614 9.83333 8 9.83333C7.72386 9.83333 7.5 9.60948 7.5 9.33333V6.66667C7.5 6.39052 7.72386 6.16667 8 6.16667Z" fill="currentColor"/><path fill-rule="evenodd" clip-rule="evenodd" d="M6.16667 1.83333C6.16667 1.55719 6.39052 1.33333 6.66667 1.33333H9.33333C9.60948 1.33333 9.83333 1.55719 9.83333 1.83333C9.83333 2.10948 9.60948 2.33333 9.33333 2.33333H6.66667C6.39052 2.33333 6.16667 2.10948 6.16667 1.83333Z" fill="currentColor"/>'),
    "clocksq": ("0 0 32 32", '<path opacity=".5" d="M4.61929 27.3807C6.57191 29.3333 9.71461 29.3333 16 29.3333C22.2854 29.3333 25.4281 29.3333 27.3807 27.3807C29.3333 25.4281 29.3333 22.2854 29.3333 16C29.3333 9.71461 29.3333 6.57191 27.3807 4.61929C25.4281 2.66667 22.2854 2.66667 16 2.66667C9.71461 2.66667 6.57191 2.66667 4.61929 4.61929C2.66667 6.57191 2.66667 9.71461 2.66667 16C2.66667 22.2854 2.66667 25.4281 4.61929 27.3807Z" fill="currentColor"/><path fill-rule="evenodd" clip-rule="evenodd" d="M16 9.66667C16.5523 9.66667 17 10.1144 17 10.6667V15.5858L20.0404 18.6262C20.431 19.0168 20.431 19.6499 20.0404 20.0404C19.6499 20.431 19.0168 20.431 18.6262 20.0404L15.2929 16.7071C15.1054 16.5196 15 16.2652 15 16V10.6667C15 10.1144 15.4477 9.66667 16 9.66667Z" fill="currentColor"/>'),
}

# ── Иконки сайдбара (sprite, 0 0 20 20) ───────────────────────────────────
_SIDE: dict[str, str] = {
    "card": '<path opacity=".5" d="M2.88706 17.1129C4.10744 18.3333 6.07163 18.3333 10 18.3333C13.9284 18.3333 15.8926 18.3333 17.1129 17.1129C18.3333 15.8926 18.3333 13.9284 18.3333 10C18.3333 6.07163 18.3333 4.10744 17.1129 2.88706C15.8926 1.66667 13.9284 1.66667 10 1.66667C6.07163 1.66667 4.10744 1.66667 2.88706 2.88706C1.66667 4.10744 1.66667 6.07163 1.66667 10C1.66667 13.9284 1.66667 15.8926 2.88706 17.1129Z" fill="currentColor"/><path d="M6.66667 12.7083C6.32149 12.7083 6.04167 12.9882 6.04167 13.3333C6.04167 13.6785 6.32149 13.9583 6.66667 13.9583H13.3333C13.6785 13.9583 13.9583 13.6785 13.9583 13.3333C13.9583 12.9882 13.6785 12.7083 13.3333 12.7083H6.66667Z" fill="currentColor"/><path fill-rule="evenodd" clip-rule="evenodd" d="M14.1667 8.54167H4.16667C3.82149 8.54167 3.54167 8.82149 3.54167 9.16667C3.54167 9.51185 3.82149 9.79167 4.16667 9.79167H15.8333C16.1785 9.79167 16.4583 9.51185 16.4583 9.16667C16.4583 8.82149 16.1785 8.54167 15.8333 8.54167H14.1667Z" fill="currentColor"/><path opacity=".7" d="M10.8333 5H9.16667C7.59532 5 6.80964 5 6.32149 5.48816C5.83333 5.97631 5.83333 6.76199 5.83333 8.33333V8.54167H14.1667V8.33333C14.1667 6.76199 14.1667 5.97631 13.6785 5.48816C13.1904 5 12.4047 5 10.8333 5Z" fill="currentColor"/>',
    "clocksq20": '<path opacity=".5" d="M2.88706 17.1129C4.10744 18.3333 6.07163 18.3333 10 18.3333C13.9284 18.3333 15.8926 18.3333 17.1129 17.1129C18.3333 15.8926 18.3333 13.9284 18.3333 10C18.3333 6.07163 18.3333 4.10744 17.1129 2.88706C15.8926 1.66667 13.9284 1.66667 10 1.66667C6.07163 1.66667 4.10744 1.66667 2.88706 2.88706C1.66667 4.10744 1.66667 6.07163 1.66667 10C1.66667 13.9284 1.66667 15.8926 2.88706 17.1129Z" fill="currentColor"/><path fill-rule="evenodd" clip-rule="evenodd" d="M10 6.04167C10.3452 6.04167 10.625 6.32149 10.625 6.66667V9.74112L12.5253 11.6414C12.7694 11.8855 12.7694 12.2812 12.5253 12.5253C12.2812 12.7694 11.8855 12.7694 11.6414 12.5253L9.55806 10.4419C9.44085 10.3247 9.375 10.1658 9.375 10V6.66667C9.375 6.32149 9.65482 6.04167 10 6.04167Z" fill="currentColor"/>',
    "users": '<circle opacity=".4" cx="12.5" cy="5" r="2.5" fill="currentColor"/><ellipse opacity=".4" cx="13.3333" cy="14.1667" rx="4.16667" ry="2.5" fill="currentColor"/><circle cx="7.50081" cy="5" r="3.33333" fill="currentColor"/><ellipse cx="7.50081" cy="14.1675" rx="5.83333" ry="3.33333" fill="currentColor"/>',
    "smile": '<path opacity=".5" d="M13.3333 6.66667H6.66667C4.30964 6.66667 3.13113 6.66667 2.3989 7.3989C1.66667 8.13113 1.66667 9.30964 1.66667 11.6667V13.3333C1.66667 15.6904 1.66667 16.8689 2.3989 17.6011C3.13113 18.3333 4.30964 18.3333 6.66667 18.3333H13.3333C15.6904 18.3333 16.8689 18.3333 17.6011 17.6011C18.3333 16.8689 18.3333 15.6904 18.3333 13.3333V11.6667C18.3333 9.30964 18.3333 8.13113 17.6011 7.3989C16.8689 6.66667 15.6904 6.66667 13.3333 6.66667Z" fill="currentColor"/><path d="M10 1.66667C9.07953 1.66667 8.33333 2.42874 8.33333 3.36879C8.33333 4.16192 8.86449 4.82834 9.58333 5.0173V6.66667H10.4167V5.0173C11.1355 4.82834 11.6667 4.16192 11.6667 3.36879C11.6667 2.42874 10.9205 1.66667 10 1.66667Z" fill="currentColor"/><path d="M7.87218 13.6646C7.59487 13.459 7.20344 13.5172 6.9979 13.7945C6.79235 14.0718 6.85052 14.4632 7.12782 14.6688C7.93816 15.2694 8.92919 15.625 10 15.625C11.0708 15.625 12.0618 15.2694 12.8722 14.6688C13.1495 14.4632 13.2077 14.0718 13.0021 13.7945C12.7966 13.5172 12.4051 13.459 12.1278 13.6646C11.5209 14.1145 10.7882 14.375 10 14.375C9.21175 14.375 8.47913 14.1145 7.87218 13.6646Z" fill="currentColor"/><path d="M13.3333 10.4167C13.3333 11.107 12.9602 11.6667 12.5 11.6667C12.0398 11.6667 11.6667 11.107 11.6667 10.4167C11.6667 9.72631 12.0398 9.16667 12.5 9.16667C12.9602 9.16667 13.3333 9.72631 13.3333 10.4167Z" fill="currentColor"/><path d="M8.33333 10.4167C8.33333 11.107 7.96024 11.6667 7.5 11.6667C7.03976 11.6667 6.66667 11.107 6.66667 10.4167C6.66667 9.72631 7.03976 9.16667 7.5 9.16667C7.96024 9.16667 8.33333 9.72631 8.33333 10.4167Z" fill="currentColor"/>',
    "dialog": '<path fill-rule="evenodd" clip-rule="evenodd" d="M8.66968 18.7339L8.8989 18.3467C9.26626 17.726 9.44994 17.4157 9.74253 17.2426C10.0351 17.0695 10.4168 17.0573 11.1801 17.0329C11.8958 17.01 12.3769 16.9476 12.7882 16.7772C13.6542 16.4185 14.3422 15.7305 14.7009 14.8645C14.9699 14.2151 14.9699 13.3917 14.9699 11.745V11.0382C14.9699 8.72441 14.9699 7.56753 14.4491 6.71767C14.1577 6.24213 13.7579 5.84231 13.2823 5.5509C12.4325 5.03011 11.2756 5.03011 8.96185 5.03011H6.84137C4.52762 5.03011 3.37074 5.03011 2.52089 5.5509C2.04535 5.84231 1.64553 6.24213 1.35412 6.71767C0.833333 7.56753 0.833333 8.72441 0.833333 11.0382V11.745C0.833333 13.3917 0.833333 14.2151 1.10235 14.8645C1.46105 15.7305 2.14905 16.4185 3.01501 16.7772C3.42632 16.9476 3.90735 17.01 4.62308 17.0329C5.3864 17.0573 5.76806 17.0695 6.06065 17.2426C6.35325 17.4157 6.53693 17.726 6.90428 18.3467L7.1335 18.7339C7.47502 19.3109 8.32817 19.3109 8.66968 18.7339Z" fill="currentColor"/><path opacity=".5" d="M12.905 0.833333C13.9607 0.833326 14.8003 0.833321 15.4736 0.897339C16.164 0.962982 16.7477 1.10058 17.2677 1.41923C17.8026 1.74706 18.2524 2.19686 18.5803 2.73184C18.8989 3.25183 19.0365 3.83555 19.1021 4.52593C19.1662 5.19922 19.1662 6.03881 19.1662 7.09452V7.81558C19.1662 8.56692 19.1662 9.16457 19.1331 9.64917C19.0993 10.145 19.0286 10.5707 18.8635 10.9693C18.46 11.9436 17.686 12.7176 16.7118 13.1211C16.6383 13.1503H14.9564C14.9699 12.8466 14.9699 12.3514 14.9699 11.7442V11.0374C14.9699 8.72359 14.9699 7.56672 14.4491 6.71686C14.1577 6.24132 13.7579 5.8415 13.2823 5.55009C12.4325 5.0293 11.2756 5.0293 8.96185 5.0293H6.84137C6.02019 5.0293 5.34474 5.0293 4.77702 5.05258V3.67725C4.84162 3.47451 4.96002 3.13126 5.17373 2.73184C5.50157 2.19686 5.95136 1.74706 6.48634 1.41923C7.00633 1.10058 7.59004 0.962982 8.28043 0.897339C8.95373 0.833321 9.79327 0.833326 10.849 0.833333H12.905Z" fill="currentColor"/>',
    "keyboard": '<path opacity=".5" d="M13.3333 4.16667H6.66667C4.30964 4.16667 3.13113 4.16667 2.3989 4.8989C1.66667 5.63113 1.66667 6.80964 1.66667 9.16667V10.8333C1.66667 13.1904 1.66667 14.3689 2.3989 15.1011C3.13113 15.8333 4.30964 15.8333 6.66667 15.8333H13.3333C15.6904 15.8333 16.8689 15.8333 17.6011 15.1011C18.3333 14.3689 18.3333 13.1904 18.3333 10.8333V9.16667C18.3333 6.80964 18.3333 5.63113 17.6011 4.8989C16.8689 4.16667 15.6904 4.16667 13.3333 4.16667Z" fill="currentColor"/><path d="M5 8.33333C5.46024 8.33333 5.83333 7.96024 5.83333 7.5C5.83333 7.03976 5.46024 6.66667 5 6.66667C4.53976 6.66667 4.16667 7.03976 4.16667 7.5C4.16667 7.96024 4.53976 8.33333 5 8.33333Z" fill="currentColor"/><path d="M7.5 8.33333C7.96024 8.33333 8.33333 7.96024 8.33333 7.5C8.33333 7.03976 7.96024 6.66667 7.5 6.66667C7.03976 6.66667 6.66667 7.03976 6.66667 7.5C6.66667 7.96024 7.03976 8.33333 7.5 8.33333Z" fill="currentColor"/><path d="M10 8.33333C10.4602 8.33333 10.8333 7.96024 10.8333 7.5C10.8333 7.03976 10.4602 6.66667 10 6.66667C9.53976 6.66667 9.16667 7.03976 9.16667 7.5C9.16667 7.96024 9.53976 8.33333 10 8.33333Z" fill="currentColor"/><path d="M12.5 8.33333C12.9602 8.33333 13.3333 7.96024 13.3333 7.5C13.3333 7.03976 12.9602 6.66667 12.5 6.66667C12.0398 6.66667 11.6667 7.03976 11.6667 7.5C11.6667 7.96024 12.0398 8.33333 12.5 8.33333Z" fill="currentColor"/><path d="M15 8.33333C15.4602 8.33333 15.8333 7.96024 15.8333 7.5C15.8333 7.03976 15.4602 6.66667 15 6.66667C14.5398 6.66667 14.1667 7.03976 14.1667 7.5C14.1667 7.96024 14.5398 8.33333 15 8.33333Z" fill="currentColor"/><path d="M14.7917 13.3333C14.7917 13.6785 14.5118 13.9583 14.1667 13.9583H5.83333C5.48816 13.9583 5.20833 13.6785 5.20833 13.3333C5.20833 12.9882 5.48816 12.7083 5.83333 12.7083H14.1667C14.5118 12.7083 14.7917 12.9882 14.7917 13.3333Z" fill="currentColor"/>',
    "maximize": '<path opacity=".5" d="M1.66667 10C1.66667 6.07163 1.66667 4.10744 2.88706 2.88706C4.10744 1.66667 6.07163 1.66667 10 1.66667C13.9284 1.66667 15.8926 1.66667 17.1129 2.88706C18.3333 4.10744 18.3333 6.07163 18.3333 10C18.3333 13.9284 18.3333 15.8926 17.1129 17.1129C15.8926 18.3333 13.9284 18.3333 10 18.3333C6.07163 18.3333 4.10744 18.3333 2.88706 17.1129C1.66667 15.8926 1.66667 13.9284 1.66667 10Z" fill="currentColor"/><path fill-rule="evenodd" clip-rule="evenodd" d="M11.0417 5.20833C10.6965 5.20833 10.4167 5.48816 10.4167 5.83333C10.4167 6.17851 10.6965 6.45833 11.0417 6.45833H12.6578L9.55806 9.55806L6.45833 12.6578V11.0417C6.45833 10.6965 6.17851 10.4167 5.83333 10.4167C5.48816 10.4167 5.20833 10.6965 5.20833 11.0417V14.1667C5.20833 14.5118 5.48816 14.7917 5.83333 14.7917H8.95833C9.30351 14.7917 9.58333 14.5118 9.58333 14.1667C9.58333 13.8215 9.30351 13.5417 8.95833 13.5417H7.34222L10.4419 10.4419L13.5417 7.34222V8.95833C13.5417 9.30351 13.8215 9.58333 14.1667 9.58333C14.5118 9.58333 14.7917 9.30351 14.7917 8.95833V5.83333C14.7917 5.48816 14.5118 5.20833 14.1667 5.20833H11.0417Z" fill="currentColor"/>',
    "exit": '<path opacity=".5" d="M7.54334 3.75C7.5 4.23136 7.5 4.83629 7.5 5.60153V14.3985C7.5 15.1637 7.5 15.7686 7.54334 16.25H6.66667C4.70248 16.25 3.72039 16.25 3.11019 15.6398C2.5 15.0296 2.5 14.0475 2.5 12.0833V7.91667C2.5 5.95248 2.5 4.97039 3.11019 4.36019C3.72039 3.75 4.70248 3.75 6.66667 3.75H7.54334Z" fill="currentColor"/><path fill-rule="evenodd" clip-rule="evenodd" d="M8.08938 2.00725C7.5 2.52974 7.5 3.48549 7.5 5.397V14.603C7.5 16.5145 7.5 17.4703 8.08938 17.9928C8.67875 18.5152 9.57961 18.3581 11.3813 18.0439L13.322 17.7054C15.3174 17.3574 16.3151 17.1833 16.9075 16.4515C17.5 15.7196 17.5 14.6611 17.5 12.5441V7.45592C17.5 5.33893 17.5 4.28043 16.9075 3.54855C16.3151 2.81666 15.3174 2.64265 13.322 2.29461L11.3813 1.95613C9.57961 1.64188 8.67875 1.48475 8.08938 2.00725ZM10.625 9.12792C10.625 8.7667 10.3452 8.47386 10 8.47386C9.65482 8.47386 9.375 8.7667 9.375 9.12792V10.8721C9.375 11.2333 9.65482 11.5262 10 11.5262C10.3452 11.5262 10.625 11.2333 10.625 10.8721V9.12792Z" fill="currentColor"/>',
    "login": '<path fill-rule="evenodd" clip-rule="evenodd" d="M8.72473 7.05806C8.48065 7.30214 8.48065 7.69786 8.72473 7.94194L10.1578 9.375H3.33333C2.98816 9.375 2.70833 9.65482 2.70833 10C2.70833 10.3452 2.98816 10.625 3.33333 10.625H10.1578L8.72473 12.0581C8.48065 12.3021 8.48065 12.6979 8.72473 12.9419C8.9688 13.186 9.36453 13.186 9.60861 12.9419L12.1086 10.4419C12.3527 10.1979 12.3527 9.80214 12.1086 9.55806L9.60861 7.05806C9.36453 6.81398 8.9688 6.81398 8.72473 7.05806Z" fill="currentColor"/><path opacity=".5" d="M10 16.6667C13.6819 16.6667 16.6667 13.6819 16.6667 10C16.6667 6.3181 13.6819 3.33333 10 3.33333V16.6667Z" fill="currentColor"/>',
}


def _icon(name: str, size: int, color: str, rot: int = 0) -> str:
    vb, body = _ICONS[name]
    rotcss = f";transform:rotate({rot}deg)" if rot else ""
    return f'<svg width="{size}" height="{size}" viewBox="{vb}" fill="none" style="color:{color}{rotcss}">{body}</svg>'


def _side(name: str, size: int, color: str) -> str:
    return f'<svg width="{size}" height="{size}" viewBox="0 0 20 20" fill="none" style="color:{color}">{_SIDE[name]}</svg>'


_CACHE: dict[str, str] = {}


def _asset_text(path: Path) -> str:
    k = str(path)
    if k not in _CACHE:
        _CACHE[k] = path.read_text(encoding="utf-8") if path.exists() else ""
    return _CACHE[k]


def _flag_svg(cur: str) -> str:
    return _asset_text(_FLAGS_DIR / f"{cur}.svg")


SESSION_N = 5  # последние N карточек = наша «золотая серия» (сессия), что до — рандом-история


@dataclass
class Trade:
    direction: str
    stake: float
    payout_pct: int
    profit: float
    open_t: datetime
    close_t: datetime
    base: str = ""
    quote: str = ""


@dataclass
class Session:
    base: str
    quote: str
    trades: list[Trade] = field(default_factory=list)

    @property
    def pair(self) -> str:
        return f"{self.base}/{self.quote}"

    @property
    def total(self) -> float:
        return round(sum(t.profit for t in self.trades), 2)

    @property
    def session_total(self) -> float:
        """Итог ТОЛЬКО сессии (последние SESSION_N сделок) — его и рекламируем."""
        return round(sum(t.profit for t in self.trades[-SESSION_N:]), 2)


def _gen_session(seed: int) -> Session:
    """Генерит историю: последние SESSION_N карточек = наша золотая серия сессии
    (ОДНА сторона, мартингейл с просадкой, итог сессии всегда +$100…+$145), а
    перед ней — несколько рандомных «старых» сделок (другие пары/стороны/итоги),
    чтобы экран читался как живая история, а не монотонный повтор."""
    rnd = random.Random(seed)
    base, quote = rnd.choice(PAIRS)
    payout = rnd.choice([96, 96, 97])
    mult = 2.1
    base_stake = rnd.choice([26.0, 28.0, 30.0, 32.0, 34.0, 36.0])
    direction = rnd.choice(["UP", "DOWN"])

    # ── СЕССИЯ: SESSION_N сделок, одна просадка в середине с последующим добором ──
    loss_at = rnd.choice([1, 2, 3])
    session: list[tuple[bool, float, int, float]] = []
    stake = base_stake
    for i in range(SESSION_N):
        if i != loss_at:
            profit, pct, nxt = round(stake * payout / 100.0, 2), payout, base_stake
            session.append((True, round(stake, 2), pct, profit))
        else:
            profit, pct, nxt = -round(stake, 2), -100, round(stake * mult, 2)
            session.append((False, round(stake, 2), pct, profit))
        stake = nxt

    # ── ФИЛЛЕР: рандомная «старая» история перед сессией ──
    filler: list[tuple[str, str, str, float, int, float]] = []
    for _ in range(rnd.choice([3, 4, 4])):  # сессия(5)+филлер ≈ 8-9 карточек на экран 960px
        fb, fq = rnd.choice(PAIRS)
        fdir = rnd.choice(["UP", "DOWN"])
        fstake = round(rnd.choice([5.0, 8.0, 12.0, 15.0, 20.0, 25.0]) + rnd.random(), 2)
        if rnd.random() < 0.62:
            fp, fpct = round(fstake * payout / 100.0, 2), payout
        else:
            fp, fpct = -fstake, -100
        filler.append((fb, fq, fdir, fstake, fpct, fp))

    # ── таймлайн сегодня: филлер раньше, сессия позже (самые свежие — внизу списка) ──
    cur = datetime.combine(date.today(), datetime.min.time()) + timedelta(
        hours=rnd.randint(10, 19), minutes=rnd.randint(0, 50))
    trades: list[Trade] = []
    for fb, fq, fdir, fstake, fpct, fp in filler:
        trades.append(Trade(fdir, round(fstake, 2), fpct, round(fp, 2),
                            cur, cur + timedelta(seconds=15), fb, fq))
        cur += timedelta(seconds=15 + rnd.randint(25, 140))
    cur += timedelta(minutes=rnd.randint(2, 9))  # пауза между старой историей и сессией
    for won, st, pct, profit in session:
        trades.append(Trade(direction, st, pct, profit, cur, cur + timedelta(seconds=15), base, quote))
        cur += timedelta(seconds=15 + rnd.randint(6, 28))

    return Session(base, quote, trades)


# ── HTML ──────────────────────────────────────────────────────────────────
def _flag_pair(base: str, quote: str) -> str:
    return f'<span class="fl fl1">{_flag_svg(base)}</span><span class="fl fl2">{_flag_svg(quote)}</span>'


def _row(t: Trade, base: str, quote: str) -> str:
    up = t.direction == "UP"
    dcol = C_GREEN if up else C_RED
    dir_html = f'<span class="dir" style="color:{dcol}">{_icon("arrow",14,dcol,0 if up else 90)}<span>{t.direction}</span></span>'
    if t.profit >= 0:
        prof = f'+${t.profit:,.2f}'.replace(",", " "); pcol, bbg, badge = C_GREEN, "rgba(128,246,188,.08)", f'+{t.payout_pct}%'
    else:
        prof = f'−${abs(t.profit):,.2f}'.replace(",", " "); pcol, bbg, badge = C_RED, "rgba(244,114,114,.08)", f'{t.payout_pct}%'
    return f'''<div class="card">
  <div class="top">
    <div class="pairbox">{_flag_pair(base, quote)}</div>
    <div class="pmeta">
      <div class="pline"><span class="pair">{base}/{quote}</span><span class="otc">OTC</span></div>
      {dir_html}
    </div>
    <div class="col"><div class="lbl">Sum</div><div class="val">${t.stake:,.2f}</div></div>
    <div class="col pcol"><div class="lbl">Profit</div>
      <div class="pwrap"><span class="val" style="color:{pcol}">{prof}</span>
      <span class="badge" style="color:{pcol};background:{bbg}">{badge}</span></div>
    </div>
    <div class="acts"><span class="act">{_icon("shield",18,C_LABEL)}</span><span class="act bx">{_icon("external",16,C_LABEL)}</span></div>
  </div>
  <div class="foot">
    <span class="fi">{_icon("clock",14,C_LABEL)}<span class="fl2x">Opening:</span> <b>{t.open_t:%H:%M:%S}</b></span>
    <span class="fsep"></span>
    <span class="fi">{_icon("flag",14,C_LABEL)}<span class="fl2x">Closing:</span> <b>{t.close_t:%H:%M:%S}</b></span>
    <span class="fsep"></span>
    <span class="fi">{_icon("stopwatch",14,C_LABEL)}<span class="fl2x">Duration:</span> <b>15 sec</b></span>
  </div>
</div>'''


def _sidebar() -> str:
    top = ["card", "clocksq20", "users", "smile", "dialog", "keyboard"]
    bot = ["maximize", "exit", "login"]
    def item(name, active=False):
        col = C_GREEN if active else C_LABEL
        cls = "sbi active" if active else "sbi"
        return f'<div class="{cls}">{_side(name,20,col)}</div>'
    top_html = item("card") + item("clocksq20", True) + "".join(item(n) for n in top[2:])
    bot_html = "".join(item(n) for n in bot)
    return f'<div class="sidebar"><div class="sbtop">{top_html}</div><div class="sbbot">{bot_html}</div></div>'


def _build_html(sess: Session) -> str:
    rows = "\n".join(_row(t, sess.base, sess.quote) for t in reversed(sess.trades))
    logo = _asset_text(_BINUI / "logo.svg")
    btc = (_BINUI / "BTC.png").as_posix()
    day = date.today().strftime("%d.%m.%Y")
    hdr_icon = _icon("clocksq", 32, C_GREEN)
    panel_w = W - SIDEBAR
    return f'''<!doctype html><html><head><meta charset="utf-8">
<style>
{_font_face()}
*{{margin:0;padding:0;box-sizing:border-box;-webkit-font-smoothing:antialiased;}}
body{{width:{W}px;background:{C_PANEL};color:{C_INK};font-family:'Gilroy',-apple-system,"Segoe UI",Roboto,Arial,sans-serif;}}
.topbar{{height:65px;border-bottom:1px solid {C_BORDER};display:flex;align-items:center;gap:14px;padding:0 20px;}}
.logo{{height:26px;display:flex;align-items:center;}} .logo svg{{height:26px;width:auto;}}
.btc{{display:flex;align-items:center;gap:8px;height:36px;padding:0 14px;border:1px solid rgba(128,246,188,.5);
  border-radius:11px;}}
.btc img{{width:22px;height:22px;border-radius:50%;}} .btc .b{{font-size:15px;font-weight:600;}}
.btc .o{{font-size:11px;font-weight:500;color:{C_LABEL};background:rgba(255,255,255,.06);padding:1px 7px;border-radius:21px;}}
.plus{{width:40px;height:36px;border:1px solid {C_BORDER};border-radius:11px;display:flex;align-items:center;justify-content:center;color:{C_LABEL};font-size:22px;font-weight:300;}}
.main{{display:flex;}}
.sidebar{{width:{SIDEBAR}px;flex:none;display:flex;flex-direction:column;align-items:center;padding:18px 0;gap:0;
  border-right:1px solid rgba(255,255,255,.04);min-height:900px;}}
.sbtop{{display:flex;flex-direction:column;gap:8px;}} .sbbot{{margin-top:auto;display:flex;flex-direction:column;gap:8px;}}
.sbi{{width:40px;height:40px;border-radius:11px;display:flex;align-items:center;justify-content:center;}}
.sbi.active{{background:rgba(128,246,188,.1);}}
.panel{{width:{panel_w}px;padding:0 0 14px;}}
.phead{{display:flex;align-items:center;gap:12px;padding:20px 18px 14px;}}
.hi{{width:40px;height:40px;display:flex;align-items:center;justify-content:center;flex:none;
  background:radial-gradient(circle 22px at 50% 50%,rgba(128,246,188,.4) 0%,rgba(128,246,188,0) 70%);}}
.htxt h1{{font-size:20px;font-weight:600;letter-spacing:.1px;}}
.htxt p{{font-size:13px;color:{C_LABEL};margin-top:3px;font-weight:500;}}
.x{{margin-left:auto;color:{C_LABEL};font-size:22px;font-weight:300;}}
.day{{display:flex;align-items:center;gap:14px;margin:4px 16px 2px;color:{C_DATE};font-size:12px;font-weight:500;}}
.day::before,.day::after{{content:"";flex:1;height:1px;background:rgba(255,255,255,.07);}}
.card{{margin:10px 16px 0;background:{C_CARD};border-radius:5px;overflow:hidden;}}
.top{{display:flex;align-items:center;gap:12px;padding:14px 16px 13px;}}
.pairbox{{position:relative;width:42px;height:28px;flex:none;}}
.fl{{position:absolute;width:28px;height:28px;border-radius:50%;overflow:hidden;top:0;}}
.fl svg{{width:100%;height:100%;display:block;}}
.fl1{{left:0;z-index:1;}} .fl2{{left:14px;z-index:2;box-shadow:0 0 0 2px {C_CARD};border-radius:50%;}}
.pmeta{{flex:none;width:128px;}}
.pline{{display:flex;align-items:center;gap:7px;}}
.pair{{font-size:16px;font-weight:600;color:{C_INK};}}
.otc{{font-size:12px;font-weight:500;color:{C_LABEL};background:rgba(255,255,255,.06);padding:1px 8px;border-radius:21px;}}
.dir{{display:flex;align-items:center;gap:4px;margin-top:5px;font-size:12px;font-weight:500;}}
.dir svg{{display:block;}}
.col{{flex:none;width:92px;}} .pcol{{width:150px;}}
.lbl{{font-size:12px;color:{C_LABEL};font-weight:500;margin-bottom:5px;}}
/* КЛИП ТОЛЬКО верхушек цифр — как на платформе (_value: lh 11, overflow hidden по вертикали) */
.val{{font-size:16px;font-weight:600;color:{C_INK};line-height:11px;overflow:hidden;padding:4px 0;margin:-4px 0;white-space:nowrap;display:inline-block;flex:none;}}
.pwrap{{display:flex;align-items:center;gap:7px;white-space:nowrap;}}
.badge{{font-size:12px;font-weight:600;padding:2px 8px 1px;border-radius:21px;}}
.acts{{margin-left:auto;display:flex;gap:7px;flex:none;}}
.act{{width:32px;height:32px;border-radius:7px;display:flex;align-items:center;justify-content:center;}}
.act.bx{{background:{C_PANEL};border-radius:5px;}}
.foot{{display:flex;align-items:center;gap:12px;padding:11px 16px;background:{C_FOOT};font-size:12px;color:{C_INK};}}
.fi{{display:flex;align-items:center;gap:5px;white-space:nowrap;}}
.fi svg{{display:block;}} .fl2x{{color:{C_LABEL};font-weight:500;}} .fi b{{font-weight:500;}}
.fsep{{width:1px;height:14px;background:rgba(255,255,255,.08);}}
</style></head><body>
<div class="topbar">
  <div class="logo">{logo}</div>
  <div class="btc"><img src="file://{btc}"><span class="b">BTC</span><span class="o">OTC</span></div>
  <div class="plus">+</div>
</div>
<div class="main">
  {_sidebar()}
  <div class="panel">
    <div class="phead">
      <div class="hi">{hdr_icon}</div>
      <div class="htxt"><h1>Trade History</h1><p>Closed positions and their results</p></div>
      <div class="x">×</div>
    </div>
    <div class="day">{day}</div>
    {rows}
  </div>
</div>
</body></html>'''


def render(out_path: str | Path, seed: int | None = None) -> tuple[str, Session]:
    from playwright.sync_api import sync_playwright
    if seed is None:
        seed = int(date.today().strftime("%Y%m%d"))
    sess = _gen_session(seed)
    out_path = str(out_path)
    tmp = Path(out_path).with_suffix(".html")
    tmp.write_text(_build_html(sess), encoding="utf-8")
    try:
        with sync_playwright() as p:
            br = p.chromium.launch(args=["--allow-file-access-from-files", "--no-sandbox"])
            try:
                ctx = br.new_context(viewport={"width": W, "height": 400}, device_scale_factor=2)
                page = ctx.new_page()
                page.goto(f"file://{tmp.as_posix()}")
                page.wait_for_timeout(400)
                page.screenshot(path=out_path, full_page=True)
            finally:
                br.close()
    finally:
        tmp.unlink(missing_ok=True)
    return out_path, sess


if __name__ == "__main__":
    import sys
    s = int(sys.argv[1]) if len(sys.argv) > 1 else None
    path, sess = render("/tmp/claude/result_shot.png", seed=s)
    print(f"{path} · {sess.pair} · итог +${sess.total:.2f} · {len(sess.trades)} сделок")
