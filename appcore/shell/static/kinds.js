/* A form whose fields depend on what is chosen: only the chosen kind's show.

   The select carries `data-shows-kinds`, and each part of the form that only
   some kinds have carries `data-kinds="split merger"`. Every kind's fields are
   in the markup, so with no script they all show and the server reads the ones
   it needs. Hidden ones are disabled too: a value typed before changing one's
   mind is not sent. */
(function () {
  "use strict";

  function show(select) {
    (select.form || document).querySelectorAll("[data-kinds]").forEach(function (part) {
      var on = part.dataset.kinds.split(" ").indexOf(select.value) !== -1;
      part.hidden = !on;
      part.querySelectorAll("input, select, textarea").forEach(function (field) {
        field.disabled = !on;
      });
    });
  }

  document.addEventListener("change", function (event) {
    if (event.target.matches("select[data-shows-kinds]")) { show(event.target); }
  });
  document.querySelectorAll("select[data-shows-kinds]").forEach(show);
})();
