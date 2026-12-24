/* A time, on the clock of the device reading it.

   The server renders `<time class="localtime" datetime="…Z">` in the timezone
   the app is set to, and this rewrites it. The browser is the one that knows
   where it is, and the date decides which daylight-saving offset applies. With
   scripting off the time is still correct, only not yours. */
(function () {
  "use strict";

  var fmt = new Intl.DateTimeFormat([], { dateStyle: "medium", timeStyle: "short" });
  document.querySelectorAll("time.localtime").forEach(function (el) {
    var when = new Date(el.getAttribute("datetime"));
    if (!isNaN(when)) { el.textContent = fmt.format(when); }
  });
})();
