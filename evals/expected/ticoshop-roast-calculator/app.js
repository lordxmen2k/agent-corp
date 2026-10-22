/* Tico Coffee Roasters -- brew calculator.
 *
 * The dose, the water and the time follow the method, the roast and
 * the number of servings. The grind is advice, not arithmetic.
 */
(function () {
  "use strict";

  var METHODS = {
    pour: {
      ratio: 15,          // grams of water per gram of coffee
      gramsPerServing: 18,
      minutes: 3,
      tip: "Bloom with twice the dose for 30 seconds, then pour slowly in circles."
    },
    espresso: {
      ratio: 2,
      gramsPerServing: 18,
      minutes: 0.5,
      tip: "Tamp level and aim for 36 grams in the cup in about 30 seconds."
    },
    french: {
      ratio: 15,
      gramsPerServing: 20,
      minutes: 4,
      tip: "Break the crust at four minutes and skim the foam before serving."
    }
  };

  var ROASTS = {
    light: { shift: -0.5, note: "Light roasts want a finer grind and a little longer." },
    medium: { shift: 0, note: "" },
    dark: { shift: 0.5, note: "Dark roasts forgive a coarse grind and a short steep." }
  };

  var GRINDS = {
    fine: "Fine",
    medium: "Medium",
    coarse: "Coarse"
  };

  var BEANS = {
    volcan: "Volcan Valley",
    tarrazu: "Tarrazu",
    brunca: "Brunca",
    daterra: "La Tierra"
  };

  function el(id) {
    return document.getElementById(id);
  }

  function formatTime(minutes) {
    var total = Math.round(minutes * 60);
    var m = Math.floor(total / 60);
    var s = total % 60;
    return m + ":" + (s < 10 ? "0" + s : s);
  }

  function recipe() {
    var method = METHODS[el("method").value] || METHODS.pour;
    var roast = ROASTS[el("roast").value] || ROASTS.medium;
    var servings = parseInt(el("servings").value, 10) || 1;
    var grind = el("grind").value;

    var dose = Math.round(method.gramsPerServing * servings);
    var ratio = method.ratio + roast.shift * 2;
    if (ratio < 1.2) {
      ratio = 1.2;
    }
    var water = Math.round(dose * ratio);
    var minutes = method.minutes + (roast.shift > 0 ? -0.25 : roast.shift * 0.5);
    if (minutes < 0.25) {
      minutes = 0.25;
    }

    var grindLabel = GRINDS[grind] || "Medium";
    if (roast.shift !== 0 && grind === "medium") {
      grindLabel = roast.shift < 0 ? "Medium-fine" : "Medium-coarse";
    }

    return {
      dose: dose,
      water: water,
      ratio: "1:" + (Math.round(ratio * 10) / 10),
      time: formatTime(minutes),
      grind: grindLabel,
      tip: roast.note ? roast.note + " " + method.tip : method.tip,
      bean: BEANS[el("bean").value] || "Volcan Valley"
    };
  }

  function render() {
    var r = recipe();
    el("dose").textContent = r.dose;
    el("water").textContent = r.water;
    el("ratio").textContent = r.ratio;
    el("time").textContent = r.time;
    el("grind-out").textContent = r.grind;
    el("tip").textContent = r.tip;
    el("servings-out").textContent = el("servings").value;
  }

  function init() {
    var form = el("brew-form");
    if (!form) {
      return;
    }
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      render();
    });
    el("servings").addEventListener("input", function () {
      el("servings-out").textContent = el("servings").value;
    });
    el("calculate").addEventListener("click", function (event) {
      event.preventDefault();
      render();
    });
    render();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
