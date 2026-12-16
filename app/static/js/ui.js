// Small progressive-enhancement helpers for the shared shell.
// Motion is skipped when the user prefers reduced motion.
(() => {
  const prefersReducedMotion = () =>
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  document.addEventListener("htmx:afterSwap", (event) => {
    if (prefersReducedMotion()) {
      return;
    }
    const target = event.detail && event.detail.target;
    if (!target || !(target instanceof Element)) {
      return;
    }
    target.classList.remove("ui-swapped");
    // Restart the CSS animation when the same target is swapped repeatedly.
    void target.offsetWidth;
    target.classList.add("ui-swapped");
    target.addEventListener(
      "animationend",
      () => target.classList.remove("ui-swapped"),
      { once: true },
    );
  });

  document.addEventListener("click", (event) => {
    const openMenu = document.querySelector(".user-menu[open]");
    if (openMenu && event.target instanceof Node && !openMenu.contains(event.target)) {
      openMenu.removeAttribute("open");
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") {
      return;
    }
    const openMenu = document.querySelector(".user-menu[open]");
    if (!openMenu) {
      return;
    }
    openMenu.removeAttribute("open");
    const trigger = openMenu.querySelector("summary");
    if (trigger) {
      trigger.focus();
    }
  });
})();
