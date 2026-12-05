// FR-4.10.20/21: show a connection error in the shared area when an htmx request fails.
// The message text comes from base.html (data-connection-error); form fields are not touched.
(() => {
  const box = document.getElementById("htmx-error");
  if (!box) {
    return;
  }

  const showConnectionError = () => {
    const message = document.createElement("p");
    message.className = "flash flash--error";
    message.textContent = box.dataset.connectionError;
    box.replaceChildren(message);
  };

  document.body.addEventListener("htmx:beforeRequest", () => {
    box.replaceChildren();
  });

  // Network failure or timeout: the request never got a response.
  document.body.addEventListener("htmx:sendError", showConnectionError);
  document.body.addEventListener("htmx:timeout", showConnectionError);
  // Only status codes not listed in htmx-config reach here (listed ones have error:false).
  document.body.addEventListener("htmx:responseError", showConnectionError);
})();
