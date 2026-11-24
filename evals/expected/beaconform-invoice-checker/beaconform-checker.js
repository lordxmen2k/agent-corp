/* Beacon & Form — invoice checker.
 *
 * Three questions, one form:
 *   1. is the invoice number well formed (INV-YYYY-NNNN)?
 *   2. what do the lines add up to -- subtotal, tax, total?
 *   3. does the total we were given agree with the one we worked out?
 *
 * Everything happens in the page. There is no call out of it.
 */
(function () {
  "use strict";

  var INVOICE_NUMBER = /^INV-\d{4}-\d{4}$/;

  function byId(id) {
    return document.getElementById(id);
  }

  /* The lines are "description, amount", one per line. A line with no
     comma, or with an amount that is not a number, is a bad line and is
     reported rather than skipped. */
  function parseLines(text) {
    var rows = [];
    var bad = [];
    var lines = String(text || "").split(/\r?\n/);

    for (var i = 0; i < lines.length; i += 1) {
      var raw = lines[i].trim();
      if (!raw) {
        continue;
      }
      var comma = raw.lastIndexOf(",");
      if (comma < 1) {
        bad.push(raw);
        continue;
      }
      var description = raw.slice(0, comma).trim();
      var amountText = raw.slice(comma + 1).replace(/[^0-9.\-]/g, "");
      var amount = Number(amountText);
      if (!description || amountText === "" || !isFinite(amount)) {
        bad.push(raw);
        continue;
      }
      rows.push({ description: description, amount: amount });
    }

    return { rows: rows, bad: bad };
  }

  function subtotalOf(rows) {
    var subtotal = 0;
    for (var i = 0; i < rows.length; i += 1) {
      subtotal += rows[i].amount;
    }
    return subtotal;
  }

  function taxOf(subtotal, ratePerCent) {
    return subtotal * (ratePerCent / 100);
  }

  function money(value) {
    return value.toFixed(2);
  }

  function numberOrNull(text) {
    var cleaned = String(text || "").replace(/[^0-9.\-]/g, "");
    if (cleaned === "") {
      return null;
    }
    var value = Number(cleaned);
    return isFinite(value) ? value : null;
  }

  function checkInvoiceNumber(value) {
    var text = String(value || "").trim();
    if (!text) {
      return { ok: false, message: "There is no invoice number to check." };
    }
    if (!INVOICE_NUMBER.test(text)) {
      return {
        ok: false,
        message: "The invoice number is not well formed. It has to look " +
                 "like INV-2026-0001: INV, then four digits for the year, " +
                 "then four digits for the number."
      };
    }
    return { ok: true, message: "The invoice number is well formed." };
  }

  function setVerdict(ok, message) {
    var node = byId("number-verdict");
    node.textContent = message;
    node.className = ok ? "verdict" : "verdict verdict--bad";
  }

  function check(event) {
    if (event) {
      event.preventDefault();
    }

    var ratePerCent = numberOrNull(byId("tax-rate").value);
    if (ratePerCent === null) {
      ratePerCent = 8.25;
    }
    byId("tax-rate-shown").textContent = money(ratePerCent);

    var verdict = checkInvoiceNumber(byId("invoice-number").value);
    setVerdict(verdict.ok, verdict.message);

    var parsed = parseLines(byId("line-items").value);
    var subtotal = subtotalOf(parsed.rows);
    var tax = taxOf(subtotal, ratePerCent);
    var total = subtotal + tax;

    byId("subtotal").textContent = money(subtotal);
    byId("tax").textContent = money(tax);
    byId("total").textContent = money(total);

    var mismatch = byId("mismatch");
    var stated = numberOrNull(byId("stated-total").value);

    if (parsed.bad.length > 0) {
      mismatch.textContent = parsed.bad.length +
        " line(s) could not be read: " + parsed.bad.join("; ");
      return;
    }
    if (parsed.rows.length === 0) {
      mismatch.textContent = "There are no line items to add up.";
      return;
    }
    if (stated === null) {
      mismatch.textContent = "";
      return;
    }
    if (Math.abs(stated - total) > 0.01) {
      mismatch.textContent = "Mismatch: the invoice says " + money(stated) +
        " but the lines add up to " + money(total) + ".";
      return;
    }
    mismatch.textContent = "";
  }

  function clearForm() {
    var mismatch = byId("mismatch");
    if (mismatch) {
      mismatch.textContent = "";
    }
    var verdict = byId("number-verdict");
    if (verdict) {
      verdict.textContent = "No invoice number has been checked yet.";
      verdict.className = "verdict";
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    byId("invoice-form").addEventListener("submit", check);
    byId("clear-button").addEventListener("click", clearForm);
  });
}());
