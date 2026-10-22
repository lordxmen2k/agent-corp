/* Drip Dash -- a one-button arcade game for Tico Coffee Roasters.
 *
 * The pour comes from the top. You move the cup left and right and
 * catch the drops. A drop you miss lands on the counter: you lose a
 * life. Three misses and the game is over.
 */
(function () {
  "use strict";

  var WIDTH = 420;
  var HEIGHT = 560;

  var CUP_WIDTH = 74;
  var CUP_HEIGHT = 46;
  var CUP_Y = HEIGHT - 86;
  var DROP_RADIUS = 7;
  var LIVES = 3;

  var canvas = null;
  var ctx = null;

  var score = 0;
  var best = 0;
  var lives = LIVES;
  var running = false;
  var over = false;

  var cupX = (WIDTH - CUP_WIDTH) / 2;
  var cupSpeed = 6;
  var keys = {};

  var drops = [];
  var spawnEvery = 46;
  var frames = 0;
  var bestKey = "tico-drip-dash-best";

  function el(id) {
    return document.getElementById(id);
  }

  function loadBest() {
    try {
      return parseInt(window.localStorage.getItem(bestKey) || "0", 10) || 0;
    } catch (err) {
      return 0;
    }
  }

  function saveBest() {
    try {
      window.localStorage.setItem(bestKey, String(best));
    } catch (err) {
      /* a private window is not a reason to stop playing */
    }
  }

  function setMessage(text, isOver) {
    var node = el("message");
    if (!node) {
      return;
    }
    node.textContent = text;
    node.className = isOver ? "message is-over" : "message";
  }

  function reset() {
    score = 0;
    lives = LIVES;
    drops = [];
    frames = 0;
    spawnEvery = 46;
    over = false;
    running = true;
    cupX = (WIDTH - CUP_WIDTH) / 2;
    el("score").textContent = "0";
    el("lives").textContent = String(lives);
    setMessage("Pouring. Catch the drops.", false);
  }

  function endGame() {
    running = false;
    over = true;
    if (score > best) {
      best = score;
      saveBest();
    }
    el("best").textContent = String(best);
    setMessage("Game over. Score " + score + ". Press Start game to pour again.", true);
  }

  function spawnDrop() {
    drops.push({
      x: 20 + Math.random() * (WIDTH - 40),
      y: -DROP_RADIUS,
      vy: 2.4 + Math.random() * 1.8
    });
  }

  function update() {
    if (!running) {
      return;
    }
    frames += 1;

    if (keys.left) {
      cupX -= cupSpeed;
    }
    if (keys.right) {
      cupX += cupSpeed;
    }
    if (cupX < 0) {
      cupX = 0;
    }
    if (cupX > WIDTH - CUP_WIDTH) {
      cupX = WIDTH - CUP_WIDTH;
    }

    if (frames % spawnEvery === 0) {
      spawnDrop();
    }
    if (frames % 600 === 0 && spawnEvery > 18) {
      spawnEvery -= 2;
    }

    for (var i = drops.length - 1; i >= 0; i -= 1) {
      var drop = drops[i];
      drop.y += drop.vy;

      var caught = drop.y + DROP_RADIUS >= CUP_Y &&
        drop.y - DROP_RADIUS <= CUP_Y + CUP_HEIGHT &&
        drop.x >= cupX && drop.x <= cupX + CUP_WIDTH;

      if (caught) {
        drops.splice(i, 1);
        score += 1;
        el("score").textContent = String(score);
        if (score > best) {
          best = score;
          el("best").textContent = String(best);
        }
        continue;
      }

      if (drop.y - DROP_RADIUS > HEIGHT) {
        drops.splice(i, 1);
        lives -= 1;
        el("lives").textContent = String(lives);
        if (lives <= 0) {
          endGame();
          return;
        }
        setMessage("Missed one. " + lives + " left.", false);
      }
    }
  }

  function drawCup() {
    ctx.fillStyle = "#4a2c1d";
    ctx.beginPath();
    ctx.moveTo(cupX, CUP_Y);
    ctx.lineTo(cupX + CUP_WIDTH, CUP_Y);
    ctx.lineTo(cupX + CUP_WIDTH - 11, CUP_Y + CUP_HEIGHT);
    ctx.lineTo(cupX + 11, CUP_Y + CUP_HEIGHT);
    ctx.closePath();
    ctx.fill();

    ctx.strokeStyle = "#b23a2a";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.ellipse(cupX + CUP_WIDTH / 2, CUP_Y, CUP_WIDTH / 2, 7, 0, 0, Math.PI * 2);
    ctx.stroke();
  }

  function draw() {
    ctx.clearRect(0, 0, WIDTH, HEIGHT);

    ctx.fillStyle = "rgba(43, 27, 18, 0.07)";
    ctx.fillRect(0, HEIGHT - 26, WIDTH, 26);

    for (var i = 0; i < drops.length; i += 1) {
      var drop = drops[i];
      ctx.fillStyle = "#d98324";
      ctx.beginPath();
      ctx.arc(drop.x, drop.y, DROP_RADIUS, 0, Math.PI * 2);
      ctx.fill();
    }

    drawCup();
  }

  function loop() {
    update();
    draw();
    if (running) {
      window.requestAnimationFrame(loop);
    }
  }

  function onKey(event, pressed) {
    var key = event.key;
    if (key === "ArrowLeft" || key === "a" || key === "A") {
      keys.left = pressed;
      event.preventDefault();
    }
    if (key === "ArrowRight" || key === "d" || key === "D") {
      keys.right = pressed;
      event.preventDefault();
    }
  }

  function init() {
    canvas = el("game");
    if (!canvas || !canvas.getContext) {
      setMessage("This browser cannot run the game.", true);
      return;
    }
    ctx = canvas.getContext("2d");
    best = loadBest();
    el("best").textContent = String(best);

    el("start").addEventListener("click", function () {
      reset();
      window.requestAnimationFrame(loop);
    });

    document.addEventListener("keydown", function (event) {
      onKey(event, true);
    });
    document.addEventListener("keyup", function (event) {
      onKey(event, false);
    });

    canvas.addEventListener("touchstart", function (event) {
      if (!event.touches.length) {
        return;
      }
      var rect = canvas.getBoundingClientRect();
      var x = (event.touches[0].clientX - rect.left) / rect.width * WIDTH;
      cupX = x - CUP_WIDTH / 2;
      if (cupX < 0) {
        cupX = 0;
      }
      if (cupX > WIDTH - CUP_WIDTH) {
        cupX = WIDTH - CUP_WIDTH;
      }
      event.preventDefault();
    }, { passive: false });

    draw();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
