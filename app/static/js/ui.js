// Small progressive-enhancement helpers for the shared shell.
// Motion is skipped when the user prefers reduced motion.
(() => {
  const prefersReducedMotion = () =>
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const setBusy = (element, busy) => {
    if (!(element instanceof Element)) {
      return;
    }
    if (busy) {
      element.setAttribute("aria-busy", "true");
    } else {
      element.removeAttribute("aria-busy");
    }
  };

  document.addEventListener("htmx:beforeRequest", (event) => {
    setBusy(event.detail && event.detail.elt, true);
  });

  document.addEventListener("htmx:afterRequest", (event) => {
    setBusy(event.detail && event.detail.elt, false);
  });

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

  const showCopyStatus = (status, message) => {
    if (!status) {
      return;
    }
    status.textContent = message;
  };

  document.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof Element)) {
      return;
    }

    const copyButton = target.closest("[data-copy-target]");
    if (copyButton) {
      const source = document.getElementById(copyButton.dataset.copyTarget);
      if (!source) {
        return;
      }
      const text = source.textContent.trim();
      const status = document.getElementById(copyButton.dataset.copyStatus);
      const copied = () => showCopyStatus(status, "Davet bağlantısı kopyalandı.");
      const failed = () =>
        showCopyStatus(status, "Bağlantı kopyalanamadı; bağlantıyı elle seçebilirsiniz.");

      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(copied).catch(failed);
      } else {
        const area = document.createElement("textarea");
        area.value = text;
        area.setAttribute("readonly", "");
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        let ok = false;
        try {
          ok = document.execCommand("copy");
        } catch {
          ok = false;
        }
        area.remove();
        if (ok) {
          copied();
        } else {
          failed();
        }
      }
      return;
    }

    const openMenu = document.querySelector(".user-menu[open]");
    if (openMenu && !openMenu.contains(target)) {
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
