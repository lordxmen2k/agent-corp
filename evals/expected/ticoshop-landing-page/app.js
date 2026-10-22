// Tico Coffee Roasters — the page's behaviour.
//
// Two small things a static page still needs: the contact form must not
// silently post nowhere, and the year in the footer must be right.

(function () {
  "use strict";

  var form = document.querySelector(".contact-form");
  if (form) {
    form.addEventListener("submit", function (event) {
      // There is no server behind this reference page, so the form says
      // so plainly instead of reloading the page and losing the message.
      event.preventDefault();
      var status = document.getElementById("form-status");
      if (!status) {
        status = document.createElement("p");
        status.id = "form-status";
        status.className = "note";
        form.appendChild(status);
      }
      status.textContent =
        "Thanks — this is the reference page, so nothing was sent. " +
        "A live deployment posts to the shop's contact endpoint.";
    });
  }

  var year = document.querySelector("[data-year]");
  if (year) {
    year.textContent = String(new Date().getFullYear());
  }
})();
