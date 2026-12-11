/**
 * الإطار المشترك لكل الصفحات. كل صفحة HTML فيها محتواها فقط (<main class="page">)،
 * وهذا الملف يبني حوله ما يتكرر:
 *   startPage(role)  صفحات ما بعد الدخول: يتأكد من الجلسة والدور، ثم يضيف الشريط العلوي
 *                    (الشعار والقائمة والجرس والحساب)، وعلى الجوال شريطًا سفليًا ولوح «المزيد».
 *   startAuthPage()  صفحات الحساب (الدخول وأخواتها): اللوحة الزرقاء بجانب النموذج.
 *
 * الصفحة مخفية (body.is-loading) حتى ينتهي ذلك، فلا يظهر محتوى لمن لا يحق له.
 */

import { auth, conversations, notifications, REFRESH_KEY, session } from "./api.js";
import { $, cx, html, raw, render } from "./dom.js";
import { fillIcons, icon } from "./icons.js";
import { roleLabel } from "./text.js";
import { iconButton, showFlash, wirePasswordToggles } from "./ui.js";

const HOME = { PATIENT: "/patient", PHARMACY: "/pharmacy/orders", ADMIN: "/admin/pharmacies" };
export const homeFor = (role) => HOME[role] ?? "/login";

/** الصفحة التي حاول المستخدم فتحها قبل الدخول: يعود إليها بعده. */
export const FROM_KEY = "medplat.from";

// short: الاسم المختصر في الشريط السفلي على الجوال. يظهر فيه أول أربعة عناصر ليست bar: false.
// [قرار المستخدم] صفحات أقل: الجرعات في الرئيسية، الصيدليات تبويب في البحث، طلبات الإدارة في
// الملف الشخصي، رئيسية الصيدلية هي «الطلبات»، والصيادلة في «ملف الصيدلية».
const NAV = {
  PATIENT: [
    { to: "/patient", label: "الرئيسية", icon: "house" },
    { to: "/patient/search", label: "البحث", icon: "search" },
    { to: "/patient/orders", label: "طلباتي", icon: "receipt_text" },
    { to: "/patient/medications", label: "أدويتي", icon: "pill" },
    // [قرار المستخدم] الرسائل مع الصيدليات. على الجوال تحت «المزيد» (وعددها على زر «المزيد»).
    { to: "/patient/messages", label: "الرسائل", icon: "messages_square", bar: false, messages: true },
    { to: "/patient/profile", label: "ملفي الشخصي", icon: "user_round", bar: false },
  ],
  PHARMACY: [
    { to: "/pharmacy/orders", label: "الطلبات", icon: "receipt_text" },
    { to: "/pharmacy/messages", label: "الرسائل", icon: "messages_square", messages: true },
    { to: "/pharmacy/inventory", label: "المخزون", icon: "boxes" },
    { to: "/pharmacy/profile", label: "ملف الصيدلية", short: "صيدليتي", icon: "store" },
    { to: "/pharmacy/requests", label: "طلبات للإدارة", icon: "inbox", bar: false },
  ],
  ADMIN: [
    { to: "/admin/pharmacies", label: "الصيدليات", icon: "store" },
    { to: "/admin/patients", label: "المرضى", icon: "users_round" },
    { to: "/admin/medications", label: "الأدوية", short: "الأدوية", icon: "pill" },
    { to: "/admin/requests", label: "طلبات للإدارة", short: "الطلبات", icon: "inbox" },
  ],
};

const WHO_ICON = { ADMIN: "shield_check", PHARMACY: "store", PATIENT: "user_round" };

/** يفتح صفحة أخرى بدل هذه (لا تبقى في سجل الرجوع). */
const go = (path) => location.replace(path);
// صفحة لن تكتمل لأن المتصفح ينتقل لغيرها: ما بعدها لا يُنفَّذ.
const never = () => new Promise(() => {});

/** شعار المنصة: كبسولة مائلة نصفها كهرماني. */
const brand = (to = "/") =>
  html`<a href="${to}" class="brand"><span class="brand__mark" aria-hidden="true"><span class="brand__capsule"></span></span><span class="brand__name">منصة الأدوية</span></a>`;

/** الرابط الحالي ضمن هذا القسم؟ رئيسية المريض فقط بالتطابق التام (كل صفحاته تبدأ بها). */
function isCurrent(to) {
  const path = location.pathname.replace(/\/+$/, "") || "/";
  return path === to || (to !== "/patient" && path.startsWith(`${to}/`));
}

/** تسجيل الخروج من هذا التبويب، ومن كل تبويبات المتصفح معه. */
export async function logout() {
  const refresh = session.refreshToken();
  session.clear();
  if (refresh) {
    try {
      await auth.logout(refresh);
    } catch {
      /* الجلسة أُزيلت محليًا في كل الأحوال */
    }
  }
  go("/login");
}

// ----------------------------------------------------------------------------- جرس الإشعارات

function startBell(bell) {
  let previous = null;
  const refresh = async () => {
    let unread;
    try {
      unread = (await notifications.unreadCount()).unread ?? 0;
    } catch {
      return;
    }
    bell.setAttribute("aria-label", `الإشعارات: ${unread} غير مقروء`);
    $(".bell__count", bell)?.remove();
    if (unread > 0) bell.insertAdjacentHTML("beforeend", `<span class="bell__count">${unread > 99 ? "99+" : unread}</span>`);
    // يهتز الجرس حين يصل إشعار جديد.
    if (previous !== null && unread > previous) {
      bell.classList.add("is-ringing");
      setTimeout(() => bell.classList.remove("is-ringing"), 900);
    }
    previous = unread;
  };
  refresh();
  setInterval(() => document.visibilityState === "visible" && refresh(), 30_000);
  document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && refresh());
  // صفحة الإشعارات تطلب تحديث العدد بعد «قراءة» إشعار.
  window.addEventListener("medplat:notifications", refresh);
}

/**
 * [قرار المستخدم] عدد الرسائل غير المقروءة بجانب «الرسائل» (وعلى زر «المزيد» في الجوال إن كانت
 * تحته). صفحة الرسائل ترسل medplat:messages بعد قراءة محادثة فيُحدَّث فورًا.
 */
function startMessagesCount(shell) {
  const targets = shell.querySelectorAll("[data-messages]");
  if (!targets.length) return;
  const refresh = async () => {
    let unread;
    try {
      unread = (await conversations.unreadCount()).unread ?? 0;
    } catch {
      return; // صيدلية لم يكتمل ملفها بعد، أو الخدمة لا ترد: بلا عدد.
    }
    targets.forEach((el) => {
      el.querySelector(".nav__count")?.remove();
      if (unread > 0) el.insertAdjacentHTML("beforeend", `<span class="nav__count" aria-label="${unread} غير مقروءة">${unread > 99 ? "99+" : unread}</span>`);
    });
  };
  refresh();
  setInterval(() => document.visibilityState === "visible" && refresh(), 30_000);
  document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && refresh());
  window.addEventListener("medplat:messages", refresh);
}

// ----------------------------------------------------------------------------- الإطار

const navLink = (item, className, size) =>
  html`<a href="${item.to}" class="${cx(className, isCurrent(item.to) && "active")}"${isCurrent(item.to) ? raw(' aria-current="page"') : ""}${
    item.messages ? raw(" data-messages") : ""
  }>${icon(item.icon, size)}<span>${item.label}</span></a>`;

/**
 * [قرار المستخدم] القائمة شريط في أعلى الصفحة: الشعار، ثم الصفحات، ثم الجرس والحساب (ومنه
 * تسجيل الخروج). على الجوال: الشعار والجرس فوق، وشريط سفلي بأهم أربع صفحات و«المزيد» يفتح لوحًا
 * من الأسفل فيه كل الصفحات وتسجيل الخروج.
 */
function buildShell(principal) {
  const main = $("main.page");
  const items = NAV[principal.role];
  const home = homeFor(principal.role);

  const shell = document.createElement("div");
  shell.className = "shell";
  render(
    shell,
    html`<header class="topbar">
        <div class="topbar__inner">
          ${brand(home)}
          <nav class="topnav" aria-label="القائمة الرئيسية">${items.map((item) => navLink(item, "topnav__item", 18))}</nav>
          <span class="grow"></span>
          <a class="bell" href="/notifications" aria-label="الإشعارات" title="الإشعارات">${icon("bell", 20)}</a>
          <div class="account">
            <button type="button" class="account__button" data-action="account" aria-haspopup="menu" aria-expanded="false" title="الحساب">
              <span class="account__avatar">${icon(WHO_ICON[principal.role], 17)}</span>
              <span class="account__role">${roleLabel[principal.role]}</span>
              ${icon("chevron_down", 16)}
            </button>
            <div class="account__menu" role="menu" hidden>
              <div class="account__who"><span class="account__avatar">${icon(WHO_ICON[principal.role], 17)}</span><span>${roleLabel[principal.role]}</span></div>
              <button type="button" class="account__item" role="menuitem" data-action="logout">${icon("log_out", 18)}<span>تسجيل الخروج</span></button>
            </div>
          </div>
        </div>
      </header>
      <div class="shell__content"></div>
      <nav class="bottom-nav" aria-label="تنقل سريع">
        ${items
          .filter((item) => item.bar !== false)
          .slice(0, 4)
          .map(
            (item) =>
              html`<a href="${item.to}" class="${cx("bottom-nav__item", isCurrent(item.to) && "active")}"${item.messages ? raw(" data-messages") : ""}>${icon(item.icon, 21)}<span>${item.short ?? item.label}</span></a>`,
          )}
        <button type="button" class="bottom-nav__item" data-action="open-menu"${items.some((item) => item.messages && item.bar === false) ? raw(" data-messages") : ""}>${icon("menu", 21)}<span>المزيد</span></button>
      </nav>
      <div class="shell__scrim" hidden></div>
      <div class="sheet" role="dialog" aria-modal="true" aria-label="كل الصفحات">
        <div class="sheet__head"><span class="strong">كل الصفحات</span>${iconButton("x", "إغلاق القائمة", { action: "close-menu", size: 20 })}</div>
        <nav class="sheet__nav" aria-label="كل الصفحات">${items.map((item) => navLink(item, "sheet__item", 20))}</nav>
        <button type="button" class="sheet__item sheet__item--logout" data-action="logout">${icon("log_out", 20)}<span>تسجيل الخروج</span></button>
      </div>`,
  );
  main.replaceWith(shell);
  $(".shell__content", shell).append(main);

  // لوح «المزيد» على الجوال
  const sheet = $(".sheet", shell);
  const scrim = $(".shell__scrim", shell);
  const setOpen = (open) => {
    sheet.classList.toggle("is-open", open);
    scrim.hidden = !open;
  };
  shell.querySelectorAll("[data-action=open-menu]").forEach((el) => el.addEventListener("click", () => setOpen(true)));
  $("[data-action=close-menu]", shell).addEventListener("click", () => setOpen(false));
  scrim.addEventListener("click", () => setOpen(false));

  // قائمة الحساب: تُفتح بالضغط، وتُغلق بالضغط خارجها أو بـ Esc
  const account = $(".account", shell);
  const toggle = $("[data-action=account]", account);
  const menu = $(".account__menu", account);
  const setMenu = (open) => {
    menu.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
  };
  toggle.addEventListener("click", () => setMenu(menu.hidden));
  document.addEventListener("click", (event) => !account.contains(event.target) && setMenu(false));
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    setMenu(false);
    setOpen(false);
  });

  shell.querySelectorAll("[data-action=logout]").forEach((el) => el.addEventListener("click", logout));
  startBell($(".bell", shell));
  startMessagesCount(shell);
}

/**
 * أول ما تستدعيه كل صفحة بعد الدخول. role: PATIENT | PHARMACY | ADMIN، أو ANY لصفحة
 * مشتركة (الإشعارات). غير المسجل يذهب لصفحة الدخول (ويعود بعدها لهذه الصفحة)، وصاحب
 * دور آخر يذهب لصفحته الرئيسية. يرجع { userId, role }.
 */
export async function startPage(role) {
  const principal = await session.check();
  if (!principal) {
    try {
      sessionStorage.setItem(FROM_KEY, location.pathname + location.search);
    } catch {
      /* لا شيء */
    }
    go("/login");
    return never();
  }
  if (role !== "ANY" && principal.role !== role) {
    go(homeFor(principal.role));
    return never();
  }

  fillIcons();
  buildShell(principal);
  // خروج من تبويب آخر، أو دخول بحساب آخر فيه: هذه الصفحة لم تعد لصاحبها.
  window.addEventListener("storage", (event) => {
    if (event.key === REFRESH_KEY && !event.newValue) {
      session.clear();
      go("/login");
    } else if (event.newValue && session.principal()?.userId !== principal.userId) {
      go("/");
    }
  });
  document.body.classList.remove("is-loading");
  showFlash();
  return principal;
}

// ----------------------------------------------------------------------------- صفحات الحساب

// كبسولات بلون المنصة: أزرق فاتح، وسماوي، وأبيض.
const FLOATIES = [
  "--w: 150px; --a: #7fb2f5; --tilt: -24deg; --t: 7s; top: 8%; left: 7%",
  "--w: 190px; --a: #bcd7fb; --tilt: 18deg; --t: 9s; --d: -3s; bottom: 11%; left: 9%",
  "--w: 92px; --a: #5fd0e0; --tilt: -52deg; --t: 6s; --d: -1.5s; top: 47%; left: 5%",
];
const ROUND_FLOATIES = [
  "--w: 50px; --a: #ffffff; --tilt: 0deg; --t: 8s; --d: -4s; top: 13%; left: 40%",
  "--w: 36px; --a: #7fb2f5; --tilt: 0deg; --t: 6.5s; --d: -2s; bottom: 7%; left: 42%",
];

/**
 * صفحات الحساب: لوحة زرقاء فيها كبسولات تطفو، وبجانبها بطاقة النموذج (main.auth__panel).
 * signedInGoesHome: من دخل أصلًا يذهب لصفحته (صفحة الدخول).
 */
export async function startAuthPage({ signedInGoesHome = false } = {}) {
  if (signedInGoesHome) {
    const principal = session.principal();
    if (principal) {
      go(homeFor(principal.role));
      return never();
    }
  }
  const main = $("main.auth__panel");
  const frame = document.createElement("div");
  frame.className = "auth";
  render(
    frame,
    html`<aside class="auth__hero">
      ${brand()}
      <p class="auth__headline display">دواؤك أقرب مما تظن</p>
      <p class="auth__lead">ابحث عن دوائك في الصيدليات القريبة، اطلبه واستلمه، ثم تابع جرعاتك في مكان واحد.</p>
      <ul class="auth__points">
        <li><span>${icon("search")}</span>اعرف أين يتوفر دواؤك وكم سعره</li>
        <li><span>${icon("store")}</span>اطلبه واستلمه من الصيدلية جاهزًا</li>
        <li><span>${icon("alarm_clock")}</span>تذكير بكل جرعة في وقتها</li>
      </ul>
      ${FLOATIES.map((style) => html`<span class="floaty" style="${style}"></span>`)}
      ${ROUND_FLOATIES.map((style) => html`<span class="floaty floaty--round" style="${style}"></span>`)}
    </aside>`,
  );
  main.replaceWith(frame);
  frame.append(main);
  fillIcons();
  wirePasswordToggles(main);
  document.body.classList.remove("is-loading");
  showFlash();
}
