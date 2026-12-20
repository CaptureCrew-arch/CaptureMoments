document.addEventListener("DOMContentLoaded", function () {
  // Auto-dismiss non-error flash alerts gently after 6 seconds
  document.querySelectorAll(".alert-success, .alert-info").forEach(function (el) {
    setTimeout(function () {
      if (window.bootstrap && bootstrap.Alert) {
        const instance = bootstrap.Alert.getOrCreateInstance(el);
        instance.close();
      }
    }, 6000);
  });

  // Toggle password visibility on login/register inputs
  document.querySelectorAll(".toggle-password").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const target = document.getElementById(btn.getAttribute("data-target"));
      if (!target) return;
      const isHidden = target.type === "password";
      target.type = isHidden ? "text" : "password";
      btn.textContent = isHidden ? "Hide" : "Show";
    });
  });

  // Ensure profile dropdown supports Escape, outside-click, and arrow navigation
  const profileBtn = document.getElementById("profileDropdownBtn");
  const profileMenu = document.getElementById("profileDropdownMenu");
  if (profileBtn && profileMenu && window.bootstrap && bootstrap.Dropdown) {
    const dropdown = bootstrap.Dropdown.getOrCreateInstance(profileBtn);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && profileMenu.classList.contains("show")) {
        dropdown.hide();
        profileBtn.focus();
      }
    });
  }
});
