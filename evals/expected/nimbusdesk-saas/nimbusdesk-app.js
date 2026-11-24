/* NimbusDesk — the app.
 *
 * Three things live here: the customers, the subscriptions they are on, and
 * the audit log. All three are kept in this browser's localStorage, so a
 * reload keeps them and nothing is sent anywhere.
 *
 * The shape of the data is the shape of the schema in nimbusdesk-schema.sql:
 * a customer, a subscription and an audit entry.
 */
(function () {
  "use strict";

  var STORAGE_KEY = "nimbusdesk.v1";

  /* The three plans. Starter is free and comes with one seat; Team is $29 a
     seat a month with five seats included; Scale is $99 a seat a month with
     twenty seats included. The monthly figure for a customer is the price of
     a seat times the number of seats. */
  var PLANS = {
    Starter: { cents: 0, includedSeats: 1 },
    Team: { cents: 2900, includedSeats: 5 },
    Scale: { cents: 9900, includedSeats: 20 }
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function readStore() {
    var raw = null;
    try {
      raw = window.localStorage.getItem(STORAGE_KEY);
    } catch (err) {
      raw = null;
    }
    if (!raw) {
      return { customers: [], subscriptions: [], audit: [] };
    }
    var parsed = null;
    try {
      parsed = JSON.parse(raw);
    } catch (err) {
      return { customers: [], subscriptions: [], audit: [] };
    }
    return {
      customers: parsed.customers || [],
      subscriptions: parsed.subscriptions || [],
      audit: parsed.audit || []
    };
  }

  function writeStore(store) {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
    } catch (err) {
      /* A browser with storage turned off still works for this session; the
         data is simply not kept. */
    }
  }

  function nowIso() {
    return new Date().toISOString();
  }

  function formatTime(iso) {
    var when = new Date(iso);
    if (isNaN(when.getTime())) {
      return iso;
    }
    return when.toLocaleString();
  }

  function money(cents) {
    return "$" + (cents / 100).toFixed(2);
  }

  function monthlyCents(planName, seats) {
    var plan = PLANS[planName];
    if (!plan) {
      return 0;
    }
    var count = Number(seats);
    if (!isFinite(count) || count < 1) {
      count = 1;
    }
    return plan.cents * count;
  }

  function record(store, action, detail) {
    store.audit.push({
      id: "a" + (store.audit.length + 1),
      action: action,
      detail: detail,
      at: nowIso()
    });
  }

  function customerId(store) {
    return "c" + (store.customers.length + 1);
  }

  function addCustomer(store, name, email, planName, seats) {
    var id = customerId(store);
    store.customers.push({
      id: id,
      name: name,
      email: email,
      status: "active",
      created_at: nowIso()
    });
    store.subscriptions.push({
      id: "s" + (store.subscriptions.length + 1),
      customer_id: id,
      plan: planName,
      seats: Number(seats),
      monthly_cents: monthlyCents(planName, seats),
      started_at: nowIso()
    });
    record(store, "customer.added",
      name + " (" + email + ") on " + planName);
    return id;
  }

  function archiveCustomer(store, id) {
    var customer = null;
    var i;
    for (i = 0; i < store.customers.length; i += 1) {
      if (store.customers[i].id === id) {
        customer = store.customers[i];
        break;
      }
    }
    if (!customer || customer.status === "archived") {
      return false;
    }
    customer.status = "archived";
    customer.archived_at = nowIso();
    record(store, "customer.archived", customer.name);
    return true;
  }

  function restoreCustomer(store, id) {
    var customer = null;
    var i;
    for (i = 0; i < store.customers.length; i += 1) {
      if (store.customers[i].id === id) {
        customer = store.customers[i];
        break;
      }
    }
    if (!customer || customer.status !== "archived") {
      return false;
    }
    customer.status = "active";
    delete customer.archived_at;
    record(store, "customer.restored", customer.name);
    return true;
  }

  function subscriptionFor(store, customerIdValue) {
    var i;
    for (i = 0; i < store.subscriptions.length; i += 1) {
      if (store.subscriptions[i].customer_id === customerIdValue) {
        return store.subscriptions[i];
      }
    }
    return null;
  }

  function renderCustomerRow(customer, subscription, archived) {
    var row = document.createElement("tr");
    var name = document.createElement("td");
    var email = document.createElement("td");
    var plan = document.createElement("td");
    var seats = document.createElement("td");
    var monthly = document.createElement("td");
    var actions = document.createElement("td");
    var button = document.createElement("button");

    name.textContent = customer.name;
    email.textContent = customer.email;

    if (subscription) {
      plan.textContent = subscription.plan;
      seats.textContent = String(subscription.seats);
      monthly.textContent = money(subscription.monthly_cents);
    } else {
      plan.textContent = "—";
      seats.textContent = "—";
      monthly.textContent = "—";
    }

    if (archived) {
      var stamp = document.createElement("span");
      stamp.className = "tag tag--archived";
      stamp.textContent = "archived";
      plan.appendChild(document.createTextNode(" "));
      plan.appendChild(stamp);
    }

    button.type = "button";
    button.className = "button--small";
    button.textContent = archived ? "Restore" : "Archive";
    button.setAttribute("data-customer", customer.id);
    button.setAttribute("data-action", archived ? "restore" : "archive");
    actions.appendChild(button);

    row.appendChild(name);
    row.appendChild(email);
    row.appendChild(plan);
    row.appendChild(seats);
    row.appendChild(monthly);
    row.appendChild(actions);
    return row;
  }

  function render() {
    var store = readStore();

    var activeBody = byId("customers-body");
    var archivedBody = byId("archived-body");
    var auditList = byId("audit-list");
    var summary = byId("customers-summary");
    var archivedSummary = byId("archived-summary");

    activeBody.textContent = "";
    archivedBody.textContent = "";
    auditList.textContent = "";

    var active = 0;
    var archived = 0;
    var recurring = 0;

    store.customers.forEach(function (customer) {
      var subscription = subscriptionFor(store, customer.id);
      if (subscription) {
        recurring += subscription.monthly_cents;
      }
      if (customer.status === "archived") {
        archived += 1;
        archivedBody.appendChild(
          renderCustomerRow(customer, subscription, true));
      } else {
        active += 1;
        activeBody.appendChild(
          renderCustomerRow(customer, subscription, false));
      }
    });

    summary.textContent = active + " active customer(s), " +
      money(recurring) + " recurring a month.";
    archivedSummary.textContent = archived +
      " archived customer(s). Archived customers keep their subscription " +
      "history and can be restored.";

    store.audit.slice().reverse().forEach(function (entry) {
      var item = document.createElement("li");
      var when = document.createElement("span");
      when.className = "audit__time";
      when.textContent = formatTime(entry.at) + " ";
      item.appendChild(when);
      item.appendChild(document.createTextNode(entry.action + " — " +
        entry.detail));
      auditList.appendChild(item);
    });
  }

  function showError(message) {
    byId("form-error").textContent = message;
  }

  function handleSubmit(event) {
    event.preventDefault();
    showError("");

    var name = byId("customer-name").value.trim();
    var email = byId("customer-email").value.trim();
    var planName = byId("customer-plan").value;
    var seats = Number(byId("customer-seats").value);

    if (!name) {
      showError("The customer needs a name.");
      return;
    }
    if (!email || email.indexOf("@") < 1) {
      showError("The customer needs an email address.");
      return;
    }
    if (!PLANS[planName]) {
      showError("That is not one of the three plans.");
      return;
    }
    if (!isFinite(seats) || seats < 1) {
      showError("A customer needs at least one seat.");
      return;
    }

    var store = readStore();
    addCustomer(store, name, email, planName, seats);
    writeStore(store);

    byId("customer-form").reset();
    byId("customer-seats").value = "1";
    render();
  }

  function handleTableClick(event) {
    var target = event.target;
    if (!target || !target.getAttribute) {
      return;
    }
    var id = target.getAttribute("data-customer");
    var action = target.getAttribute("data-action");
    if (!id || !action) {
      return;
    }
    var store = readStore();
    if (action === "archive") {
      archiveCustomer(store, id);
    } else if (action === "restore") {
      restoreCustomer(store, id);
    }
    writeStore(store);
    render();
  }

  function handleReset() {
    var store = { customers: [], subscriptions: [], audit: [] };
    record(store, "data.reset", "every customer was cleared");
    writeStore(store);
    render();
  }

  document.addEventListener("DOMContentLoaded", function () {
    byId("customer-form").addEventListener("submit", handleSubmit);
    byId("customers-table").addEventListener("click", handleTableClick);
    byId("archived-table").addEventListener("click", handleTableClick);
    byId("reset-button").addEventListener("click", handleReset);
    render();
  });
}());
