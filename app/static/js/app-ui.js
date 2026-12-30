/**
 * PresensiPintar SMP — Modul UI Interaktif & Keamanan Frontend (Terdaftar Sah)
 * Mencakup:
 * 1. Notifikasi Toast (SweetAlert2 Toast)
 * 2. Dialog Konfirmasi SweetAlert2 (Soft Delete, Logout, Perubahan Status)
 * 3. Modal Interaktif: Draggable, Maximizable, dan HANYA bisa ditutup via tombol X / Tutup / Batal
 * 4. Animasi Loading Spinner pada setiap tombol submit/aksi (mencegah double-submit)
 * 5. Injeksi otomatis CSRF Token pada seluruh form POST & fetch()
 */

(function () {
  "use strict";

  // =========================================================
  // 1. HELPER CSRF TOKEN
  // =========================================================
  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content) return meta.content;
    const match = document.cookie.match(/(?:^|;\s*)presensi_csrf=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function injectCsrfIntoForms() {
    const token = getCsrfToken();
    if (!token) return;
    document.querySelectorAll('form[method="post"], form[method="POST"]').forEach((form) => {
      let input = form.querySelector('input[name="csrf_token"]');
      if (!input) {
        input = document.createElement("input");
        input.type = "hidden";
        input.name = "csrf_token";
        form.appendChild(input);
      }
      input.value = token;
    });
  }

  // Override fetch untuk otomatis menyertakan X-CSRF-Token pada mutasi same-origin
  const _origFetch = window.fetch;
  window.fetch = function (resource, init) {
    const opts = init ? Object.assign({}, init) : {};
    const method = (opts.method || "GET").toUpperCase();
    if (["POST", "PUT", "DELETE", "PATCH"].includes(method)) {
      opts.headers = new Headers(opts.headers || {});
      if (!opts.headers.has("X-CSRF-Token")) {
        opts.headers.set("X-CSRF-Token", getCsrfToken());
      }
    }
    return _origFetch.call(this, resource, opts);
  };

  // =========================================================
  // 2. NOTIFIKASI TOAST (SweetAlert2)
  // =========================================================
  window.AppToast = {
    show: function (message, icon) {
      if (!message) return;
      const type = icon || "success";
      if (typeof Swal !== "undefined") {
        const Toast = Swal.mixin({
          toast: true,
          position: "top-end",
          showConfirmButton: false,
          timer: 3800,
          timerProgressBar: true,
          background: "#ffffff",
          color: "#0f172a",
          customClass: {
            popup: "rounded-xl shadow-lg border border-slate-200",
          },
          didOpen: (toast) => {
            toast.onmouseenter = Swal.stopTimer;
            toast.onmouseleave = Swal.resumeTimer;
          },
        });
        Toast.fire({ icon: type, title: message });
      } else {
        console.log("[Toast]", type, message);
      }
    },
  };

  // =========================================================
  // 3. KONFIRMASI SWEETALERT2 (SOFT DELETE & LOGOUT)
  // =========================================================
  window.AppSwal = {
    confirmDelete: function (form, itemLabel) {
      const label = itemLabel || "data ini";
      if (typeof Swal === "undefined") {
        form.submit();
        return;
      }
      Swal.fire({
        title: "Konfirmasi Penghapusan",
        html:
          '<p class="text-sm text-slate-600">Apakah Anda yakin ingin menghapus <strong class="text-slate-900">' +
          label +
          '</strong>?</p><p class="text-xs text-rose-600 mt-2"><i class="fa-solid fa-shield-halved mr-1"></i>Data akan diarsipkan secara aman (Soft Delete) dan tercatat di Audit Log.</p>',
        icon: "warning",
        showCancelButton: true,
        confirmButtonText: '<i class="fa-solid fa-trash-can mr-1.5"></i> Ya, Hapus Data',
        cancelButtonText: "Batal",
        confirmButtonColor: "#dc2626",
        cancelButtonColor: "#64748b",
        reverseButtons: true,
        allowOutsideClick: false,
        allowEscapeKey: false,
      }).then((result) => {
        if (result.isConfirmed) {
          form.dataset.swalConfirmed = "true";
          const btn = form.querySelector('button[type="submit"]');
          if (btn) window.AppLoading.start(btn, "Menghapus...");
          form.submit();
        }
      });
    },

    confirmAction: function (options) {
      if (typeof Swal === "undefined") {
        if (options.onConfirm) options.onConfirm();
        return;
      }
      Swal.fire({
        title: options.title || "Konfirmasi Tindakan",
        text: options.text || "Apakah Anda yakin ingin melanjutkan tindakan ini?",
        icon: options.icon || "question",
        showCancelButton: true,
        confirmButtonText: options.confirmText || "Ya, Lanjutkan",
        cancelButtonText: options.cancelText || "Batal",
        confirmButtonColor: "#659287",
        cancelButtonColor: "#64748b",
        reverseButtons: true,
        allowOutsideClick: false,
        allowEscapeKey: false,
      }).then((result) => {
        if (result.isConfirmed && options.onConfirm) {
          options.onConfirm();
        }
      });
    },
  };

  function bindSweetAlertConfirmations() {
    // 1. Form dengan data-confirm-delete atau aksi /delete
    document.querySelectorAll("form").forEach((form) => {
      const action = (form.getAttribute("action") || "").toLowerCase();
      const inlineConfirm = form.getAttribute("onsubmit") || "";
      const isDeleteForm =
        form.hasAttribute("data-confirm-delete") ||
        action.includes("/delete") ||
        inlineConfirm.includes("confirm(");

      if (isDeleteForm) {
        if (inlineConfirm.includes("confirm(")) {
          form.removeAttribute("onsubmit");
        }
        form.addEventListener("submit", function (e) {
          if (form.dataset.swalConfirmed === "true") return;
          e.preventDefault();
          const label = form.getAttribute("data-confirm-delete") || "data terpilih";
          window.AppSwal.confirmDelete(form, label);
        });
      } else if (form.hasAttribute("data-confirm-status")) {
        form.addEventListener("submit", function (e) {
          if (form.dataset.swalConfirmed === "true") return;
          e.preventDefault();
          const msg = form.getAttribute("data-confirm-status") || "Apakah Anda yakin ingin mengubah status data ini?";
          window.AppSwal.confirmAction({
            title: "Konfirmasi Perubahan Status",
            text: msg,
            icon: "question",
            confirmText: "Ya, Lanjutkan",
            cancelText: "Batal",
            onConfirm: function () {
              form.dataset.swalConfirmed = "true";
              const btn = form.querySelector('button[type="submit"]');
              if (btn) window.AppLoading.start(btn, "Memproses...");
              form.submit();
            },
          });
        });
      }
    });

    // 2. Link logout dengan konfirmasi SweetAlert2
    document.querySelectorAll('a[href="/logout"], [data-confirm-logout]').forEach((el) => {
      el.addEventListener("click", function (e) {
        e.preventDefault();
        const href = el.getAttribute("href") || "/logout";
        window.AppSwal.confirmAction({
          title: "Keluar dari Sistem?",
          text: "Sesi aktif Anda akan ditutup dan aktivitas keluar akan dicatat pada Audit Log.",
          icon: "question",
          confirmText: '<i class="fa-solid fa-right-from-bracket mr-1.5"></i> Ya, Keluar',
          cancelText: "Batal",
          onConfirm: function () {
            window.location.href = href;
          },
        });
      });
    });
  }

  // =========================================================
  // 4. ANIMASI LOADING TOMBOL (PREVENT DOUBLE SUBMIT)
  // =========================================================
  window.AppLoading = {
    start: function (btn, loadingText) {
      if (!btn || btn.dataset.isLoading === "true") return;
      btn.dataset.isLoading = "true";
      btn.dataset.originalHtml = btn.innerHTML;
      btn.disabled = true;
      const text = loadingText || btn.getAttribute("data-loading-text") || "Memproses...";
      btn.innerHTML =
        '<i class="fa-solid fa-circle-notch fa-spin mr-1.5"></i><span>' + text + "</span>";
    },
    stop: function (btn) {
      if (!btn || btn.dataset.isLoading !== "true") return;
      btn.dataset.isLoading = "false";
      btn.disabled = false;
      if (btn.dataset.originalHtml) {
        btn.innerHTML = btn.dataset.originalHtml;
      }
    },
  };

  function bindButtonLoadingStates() {
    document.querySelectorAll("form").forEach((form) => {
      form.addEventListener("submit", function (e) {
        if (e.defaultPrevented) return;
        const submitBtn =
          form.querySelector('button[type="submit"]:not([data-no-loading])') ||
          form.querySelector('button:not([type="button"]):not([data-no-loading])');
        if (submitBtn) {
          window.AppLoading.start(submitBtn);
        }
      });
    });
  }

  // =========================================================
  // 5. MODAL INTERAKTIF (DRAG + MAXIMIZE + STRICT CLOSE ONLY)
  // =========================================================
  function enhanceModal(modalEl) {
    if (!modalEl || modalEl.dataset.enhanced === "true") return;
    modalEl.dataset.enhanced = "true";

    const dialog = modalEl.querySelector(".app-modal-dialog, .modal-dialog");
    const header = modalEl.querySelector(".app-modal-header, .modal-header");
    if (!dialog || !header) return;

    // Pastikan tombol kontrol Maximize + Close (X) ada di header
    let controls = header.querySelector(".app-modal-controls");
    if (!controls) {
      controls = document.createElement("div");
      controls.className = "app-modal-controls";

      // Tombol Maximize / Restore
      const maxBtn = document.createElement("button");
      maxBtn.type = "button";
      maxBtn.className = "app-modal-icon-btn";
      maxBtn.title = "Perbesar / Kembalikan Ukuran";
      maxBtn.innerHTML = '<i class="fa-solid fa-up-right-and-down-left-from-center text-xs"></i>';
      maxBtn.addEventListener("click", function (ev) {
        ev.stopPropagation();
        const isMax = dialog.classList.toggle("is-maximized");
        maxBtn.innerHTML = isMax
          ? '<i class="fa-solid fa-down-left-and-up-right-to-center text-xs"></i>'
          : '<i class="fa-solid fa-up-right-and-down-left-from-center text-xs"></i>';
      });
      controls.appendChild(maxBtn);

      // Pindahkan atau buat tombol X
      let existingClose = header.querySelector(".btn-close, [data-modal-close], [data-coreui-dismiss='modal']");
      if (existingClose) {
        existingClose.className = "app-modal-icon-btn";
        existingClose.innerHTML = '<i class="fa-solid fa-xmark text-sm"></i>';
        existingClose.setAttribute("data-modal-close", "true");
        controls.appendChild(existingClose);
      } else {
        const closeBtn = document.createElement("button");
        closeBtn.type = "button";
        closeBtn.className = "app-modal-icon-btn";
        closeBtn.title = "Tutup Modal";
        closeBtn.setAttribute("data-modal-close", "true");
        closeBtn.innerHTML = '<i class="fa-solid fa-xmark text-sm"></i>';
        controls.appendChild(closeBtn);
      }

      header.appendChild(controls);
    }

    // Bind tombol tutup (X dan Tutup / Batal)
    modalEl
      .querySelectorAll("[data-modal-close], [data-coreui-dismiss='modal'], [data-bs-dismiss='modal']")
      .forEach((btn) => {
        btn.addEventListener("click", function () {
          window.AppModal.close(modalEl);
        });
      });

    // STRICT CLOSE: Klik backdrop TIDAK menutup modal (beri efek getar ringan)
    modalEl.addEventListener("mousedown", function (e) {
      if (e.target === modalEl) {
        dialog.classList.remove("modal-shake");
        void dialog.offsetWidth;
        dialog.classList.add("modal-shake");
      }
    });

    // DRAGGABLE melalui header modal
    let isDragging = false;
    let startX = 0;
    let startY = 0;
    let offsetX = 0;
    let offsetY = 0;

    header.addEventListener("mousedown", function (e) {
      if (e.target.closest("button") || dialog.classList.contains("is-maximized")) return;
      isDragging = true;
      startX = e.clientX - offsetX;
      startY = e.clientY - offsetY;
      document.body.style.userSelect = "none";
    });

    document.addEventListener("mousemove", function (e) {
      if (!isDragging) return;
      offsetX = e.clientX - startX;
      offsetY = e.clientY - startY;
      dialog.style.transform = "translate(" + offsetX + "px, " + offsetY + "px)";
    });

    document.addEventListener("mouseup", function () {
      if (!isDragging) return;
      isDragging = false;
      document.body.style.userSelect = "";
    });

    modalEl._resetPosition = function () {
      offsetX = 0;
      offsetY = 0;
      dialog.style.transform = "translate(0px, 0px)";
      dialog.classList.remove("is-maximized");
    };
  }

  window.AppModal = {
    open: function (target) {
      const modalEl = typeof target === "string" ? document.querySelector(target) : target;
      if (!modalEl) return;
      enhanceModal(modalEl);
      if (modalEl._resetPosition) modalEl._resetPosition();
      modalEl.classList.add("is-open");
      document.body.style.overflow = "hidden";
    },
    close: function (target) {
      const modalEl = typeof target === "string" ? document.querySelector(target) : target;
      if (!modalEl) return;
      modalEl.classList.remove("is-open");
      const anyOpen = document.querySelector(".app-modal.is-open, .modal.is-open");
      if (!anyOpen) document.body.style.overflow = "";
    },
  };

  function bindModalTriggers() {
    document.querySelectorAll(".app-modal, .modal").forEach(enhanceModal);
    document
      .querySelectorAll("[data-modal-target], [data-coreui-toggle='modal'], [data-bs-toggle='modal']")
      .forEach((trigger) => {
        trigger.addEventListener("click", function (e) {
          e.preventDefault();
          const sel =
            trigger.getAttribute("data-modal-target") ||
            trigger.getAttribute("data-coreui-target") ||
            trigger.getAttribute("data-bs-target");
          if (sel) window.AppModal.open(sel);
        });
      });
  }

  // =========================================================
  // 6. SIDEBAR MOBILE & DESKTOP SHOW/HIDE TOGGLE
  // =========================================================
  function bindSidebarToggle() {
    const sidebar = document.getElementById("appSidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    const openBtn = document.getElementById("sidebarOpenBtn");
    const closeBtn = document.getElementById("sidebarCloseBtn");
    const desktopToggleBtn = document.getElementById("sidebarDesktopToggleBtn");

    function openSidebar() {
      if (!sidebar) return;
      sidebar.classList.remove("-translate-x-full");
      if (backdrop) backdrop.classList.remove("hidden");
    }

    function closeSidebar() {
      if (!sidebar) return;
      sidebar.classList.add("-translate-x-full");
      if (backdrop) backdrop.classList.add("hidden");
    }

    if (openBtn) openBtn.addEventListener("click", openSidebar);
    if (closeBtn) closeBtn.addEventListener("click", closeSidebar);
    if (backdrop) backdrop.addEventListener("click", closeSidebar);

    // Pulihkan state show/hide sidebar desktop dari localStorage
    try {
      if (localStorage.getItem("sisfo_sidebar_collapsed") === "1") {
        document.body.classList.add("sidebar-collapsed");
      }
    } catch (e) {}

    if (desktopToggleBtn) {
      desktopToggleBtn.addEventListener("click", function () {
        const collapsed = document.body.classList.toggle("sidebar-collapsed");
        try {
          localStorage.setItem("sisfo_sidebar_collapsed", collapsed ? "1" : "0");
        } catch (e) {}
      });
    }
  }

  // =========================================================
  // 7. GLOBAL SPA NAVIGATION ENGINE (TANPA RELOAD HALAMAN)
  // =========================================================
  function shouldInterceptSpaLink(anchor) {
    if (!anchor || !anchor.href) return false;
    if (anchor.target && anchor.target !== "_self") return false;
    if (anchor.hasAttribute("download") || anchor.hasAttribute("data-no-spa") || anchor.hasAttribute("data-confirm-logout")) return false;
    let url;
    try {
      url = new URL(anchor.href, window.location.origin);
    } catch (e) {
      return false;
    }
    if (url.origin !== window.location.origin) return false;
    const p = url.pathname.toLowerCase();
    if (
      p === "/logout" ||
      p === "/login" ||
      p === "/register" ||
      p.includes("export") ||
      p.includes("print") ||
      p.startsWith("/static/") ||
      p.startsWith("/api/")
    ) {
      return false;
    }
    if (url.pathname === window.location.pathname && url.hash) return false;
    return true;
  }

  function updateSidebarActiveState(targetPath) {
    document.querySelectorAll("#appSidebar nav a").forEach((a) => {
      const hrefPath = new URL(a.href, window.location.origin).pathname;
      const isActive = hrefPath === targetPath;
      a.classList.toggle("bg-brand-50", isActive);
      a.classList.toggle("text-brand-700", isActive);
      a.classList.toggle("font-semibold", isActive);
      a.classList.toggle("border", isActive);
      a.classList.toggle("border-brand-200/70", isActive);
      a.classList.toggle("text-slate-600", !isActive);
      const icon = a.querySelector("i");
      if (icon) {
        icon.classList.toggle("text-brand-600", isActive);
        icon.classList.toggle("text-slate-400", !isActive);
      }
    });
  }

  async function navigateSPA(url, pushHistory = true) {
    const mainEl = document.getElementById("spaMainContent");
    if (!mainEl) {
      window.location.href = url;
      return;
    }
    const bar = document.getElementById("spaTopProgressBar");
    if (bar) {
      bar.style.opacity = "1";
      bar.style.width = "35%";
    }
    try {
      const resp = await fetch(url, { headers: { "X-Requested-With": "spa-nav" } });
      if (resp.redirected && (resp.url.includes("/login") || resp.url.includes("/register"))) {
        window.location.href = resp.url;
        return;
      }
      if (!resp.ok) {
        window.location.href = url;
        return;
      }
      if (bar) bar.style.width = "75%";
      const htmlText = await resp.text();
      const doc = new DOMParser().parseFromString(htmlText, "text/html");
      const nextMain = doc.getElementById("spaMainContent");
      if (!nextMain) {
        window.location.href = url;
        return;
      }

      // Muat stylesheet tambahan jika halaman tujuan membutuhkannya (mis. Leaflet CSS)
      doc.querySelectorAll('head link[rel="stylesheet"]').forEach((lnk) => {
        const href = lnk.getAttribute("href");
        if (href && !document.querySelector('link[href="' + href + '"]')) {
          const newLnk = document.createElement("link");
          newLnk.rel = "stylesheet";
          newLnk.href = href;
          document.head.appendChild(newLnk);
        }
      });

      // Tukar konten utama, judul, & breadcrumb
      mainEl.innerHTML = nextMain.innerHTML;
      if (doc.title) document.title = doc.title;
      const nextBc = doc.getElementById("spaBreadcrumb");
      const currBc = document.getElementById("spaBreadcrumb");
      if (nextBc && currBc) currBc.innerHTML = nextBc.innerHTML;

      const parsedUrl = new URL(url, window.location.origin);
      if (pushHistory) {
        window.history.pushState({ spa: true }, "", parsedUrl.pathname + parsedUrl.search);
      }
      updateSidebarActiveState(parsedUrl.pathname);

      // Tutup sidebar mobile jika terbuka
      const sidebar = document.getElementById("appSidebar");
      const backdrop = document.getElementById("sidebarBackdrop");
      if (sidebar && window.innerWidth < 1024) {
        sidebar.classList.add("-translate-x-full");
        if (backdrop) backdrop.classList.add("hidden");
      }

      // Re-bind CSRF, modal interaktif, SweetAlert2, loading tombol
      injectCsrfIntoForms();
      bindModalTriggers();
      bindSweetAlertConfirmations();
      bindButtonLoadingStates();

      // Muat & jalankan skrip halaman tujuan (kecuali app-ui.js & tailwind/swal yang sudah dimuat)
      const bodyScripts = Array.from(doc.querySelectorAll("body script"));
      for (const s of bodyScripts) {
        const src = s.getAttribute("src");
        if (src) {
          if (src.includes("app-ui.js") || src.includes("tailwindcss") || src.includes("sweetalert2")) continue;
          if (!document.querySelector('script[src="' + src + '"]')) {
            await new Promise((resolve) => {
              const ns = document.createElement("script");
              ns.src = src;
              ns.onload = resolve;
              ns.onerror = resolve;
              document.body.appendChild(ns);
            });
          }
        } else if (s.textContent && s.textContent.trim()) {
          const ns = document.createElement("script");
          ns.textContent = s.textContent;
          mainEl.appendChild(ns);
        }
      }

      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (err) {
      window.location.href = url;
    } finally {
      if (bar) {
        bar.style.width = "100%";
        setTimeout(() => {
          bar.style.opacity = "0";
          bar.style.width = "0%";
        }, 220);
      }
    }
  }

  function bindSpaNavigation() {
    if (!document.getElementById("spaMainContent")) return;
    document.addEventListener("click", function (e) {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
      const anchor = e.target.closest("a[href]");
      if (!anchor || !shouldInterceptSpaLink(anchor)) return;
      e.preventDefault();
      navigateSPA(anchor.href, true);
    });
    window.addEventListener("popstate", function () {
      navigateSPA(window.location.href, false);
    });
  }

  // =========================================================
  // INISIALISASI SAAT DOM SIAP
  // =========================================================
  document.addEventListener("DOMContentLoaded", function () {
    injectCsrfIntoForms();
    bindModalTriggers();
    bindSweetAlertConfirmations();
    bindButtonLoadingStates();
    bindSidebarToggle();
    bindSpaNavigation();

    // Tampilkan Flash Toast dari server jika tersedia
    const flashEl = document.getElementById("serverFlashToast");
    if (flashEl && flashEl.dataset.message) {
      window.AppToast.show(flashEl.dataset.message, flashEl.dataset.category || "success");
    }
  });
})();
