/* A form that a file can fill in: choosing the file is enough.

   `data-fills` on the file's input is the address that reads it. The whole form goes,
   so that what is typed already comes back with what the file says, and nothing in it
   has to be finished first. */
(function () {
  "use strict";

  document.addEventListener("change", function (event) {
    var file = event.target;
    if (!file.matches("input[data-fills]") || !file.files.length) { return; }
    // Made for this and taken away again: Enter presses a form's first submit button,
    // and that has to stay the one that saves.
    var button = document.createElement("button");
    button.hidden = true;
    button.formAction = file.dataset.fills;
    button.formEnctype = "multipart/form-data";
    button.formNoValidate = true;
    file.form.appendChild(button);
    file.form.requestSubmit(button);
    button.remove();
    // It has gone with the form. Coming back to this page, the same file can be chosen
    // again, which a browser says nothing about while it is still the one chosen.
    file.value = "";
  });
})();
