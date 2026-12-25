/* Charts of the funding page, drawn as SVG from the #funding-data JSON. */
(function () {
  "use strict";
  var data = JSON.parse(document.getElementById("funding-data").textContent);
  var HEIGHT = 240, TOP = 20, BOTTOM = 24, LEFT = 44, RIGHT = 14;
  var euros = new Intl.NumberFormat("fr-FR", {style: "currency", currency: "EUR"});

  function el(parent, name, attrs, text) {
    var node = document.createElementNS("http://www.w3.org/2000/svg", name);
    Object.keys(attrs).forEach(function (key) { node.setAttribute(key, attrs[key]); });
    if (text !== undefined) node.textContent = text;
    parent.appendChild(node);
    return node;
  }

  // Round tick values covering [min, max]
  function ticks(min, max) {
    var raw = (max - min || 1) / 4;
    var power = Math.pow(10, Math.floor(Math.log10(raw)));
    var step = [1, 2, 5, 10].find(function (n) { return n * power >= raw; }) * power;
    var values = [];
    for (var i = Math.floor(min / step); i <= Math.ceil(max / step); i++) values.push(i * step);
    return values;
  }

  // Column with a rounded top and a square baseline
  function column(x, y, width, height) {
    var r = Math.min(4, height, width / 2);
    return "M" + x + "," + (y + height) + "v" + (r - height) +
      "q0," + -r + " " + r + "," + -r + "h" + (width - 2 * r) +
      "q" + r + ",0 " + r + "," + r + "v" + (height - r) + "z";
  }

  function chart(id, rows, series, title, draw) {
    var box = document.getElementById(id), selected = null;

    function render() {
      box.textContent = "";
      var width = box.clientWidth, slot = (width - LEFT - RIGHT) / rows.length;
      var all = [0];
      rows.forEach(function (row) {
        series.forEach(function (s) { all.push(row[s.key]); });
      });
      var scale = ticks(Math.min.apply(null, all), Math.max.apply(null, all));
      var low = scale[0], high = scale[scale.length - 1];
      function x(i) { return LEFT + slot * (i + 0.5); }
      function y(v) { return TOP + (HEIGHT - TOP - BOTTOM) * (high - v) / (high - low); }

      var svg = el(box, "svg", {width: width, height: HEIGHT, tabindex: 0,
                                role: "img", "aria-label": title});
      var hover = el(svg, "g", {});
      scale.forEach(function (v) {
        el(svg, "line", {class: v === 0 ? "axis" : "grid", x1: LEFT, x2: width - RIGHT, y1: y(v), y2: y(v)});
        el(svg, "text", {x: LEFT - 8, y: y(v) + 4, "text-anchor": "end"}, v.toLocaleString("fr-FR"));
      });
      var every = Math.ceil(64 / slot);
      rows.forEach(function (row, i) {
        if ((rows.length - 1 - i) % every === 0 && x(i) > LEFT + 20) {
          el(svg, "text", {x: Math.min(x(i), width - 24), y: HEIGHT - 6, "text-anchor": "middle"}, row.label);
        }
      });
      draw(svg, x, y, slot);

      var tip = document.createElement("div");
      tip.className = "funding-tip";
      tip.setAttribute("role", "status");
      tip.hidden = true;
      box.appendChild(tip);

      function show(i) {
        selected = i;
        hover.textContent = "";
        tip.hidden = i === null;
        if (i === null) return;
        if (series.length > 1) {
          el(hover, "rect", {class: "band", x: x(i) - slot / 2, y: TOP, width: slot, height: HEIGHT - TOP - BOTTOM});
        } else {
          el(hover, "line", {class: "cursor", x1: x(i), x2: x(i), y1: TOP, y2: HEIGHT - BOTTOM});
        }
        tip.textContent = rows[i].label;
        series.forEach(function (s) {
          var line = document.createElement("div"), key = document.createElement("i");
          var value = document.createElement("b");
          key.style.background = "var(--" + s.color + ")";
          value.textContent = euros.format(rows[i][s.key]);
          line.append(key, value, s.name);
          tip.appendChild(line);
        });
        var left = x(i) + 12;
        if (left + tip.offsetWidth > width) left = x(i) - 12 - tip.offsetWidth;
        tip.style.left = Math.max(0, left) + "px";
      }
      function clamp(i) { return Math.max(0, Math.min(rows.length - 1, i)); }
      function track(e) {
        show(clamp(Math.floor((e.clientX - svg.getBoundingClientRect().left - LEFT) / slot)));
      }
      svg.addEventListener("pointermove", track);
      svg.addEventListener("pointerdown", track);
      svg.addEventListener("pointerleave", function () { show(null); });
      svg.addEventListener("blur", function () { show(null); });
      svg.addEventListener("focus", function () {
        if (selected === null && svg.matches(":focus-visible")) show(rows.length - 1);
      });
      svg.addEventListener("keydown", function (e) {
        var move = {ArrowLeft: -1, ArrowRight: 1}[e.key];
        if (!move) return;
        e.preventDefault();
        show(selected === null ? rows.length - 1 : clamp(selected + move));
      });
    }

    render();
    var drawn = box.clientWidth;
    window.addEventListener("resize", function () {
      if (box.clientWidth === drawn) return;
      drawn = box.clientWidth;
      selected = null;
      render();
    });
  }

  chart("balance-chart", data.months, [{key: "balance", name: "Solde", color: "income"}],
    "Courbe du solde en fin de mois ; valeurs dans le détail par mois", function (svg, x, y) {
      var points = data.months.map(function (m, i) { return x(i) + "," + y(m.balance); });
      var last = data.months.length - 1, end = data.months[last].balance;
      el(svg, "path", {class: "area", d: "M" + x(0) + "," + y(0) + "L" + points.join("L") + "L" + x(last) + "," + y(0) + "z"});
      el(svg, "path", {class: "line", d: "M" + points.join("L")});
      el(svg, "circle", {class: "dot", cx: x(last), cy: y(end), r: 5});
      // Below the line when it comes down to the last point, if there is room
      var below = last > 0 && data.months[last - 1].balance > end && y(end) + 28 < y(0);
      el(svg, "text", {class: "value", x: x(last) + 6, y: y(end) + (below ? 20 : -10), "text-anchor": "end"}, euros.format(end));
    });

  chart("flow-chart", data.quarters,
    [{key: "income", name: "Recettes", color: "income"}, {key: "expense", name: "Dépenses", color: "expense"}],
    "Recettes et dépenses par trimestre ; valeurs dans le détail par mois", function (svg, x, y, slot) {
      var width = Math.max(2, Math.min(24, slot * 0.35));
      data.quarters.forEach(function (q, i) {
        if (q.income) el(svg, "path", {class: "income", d: column(x(i) - width - 1, y(q.income), width, y(0) - y(q.income))});
        if (q.expense) el(svg, "path", {class: "expense", d: column(x(i) + 1, y(q.expense), width, y(0) - y(q.expense))});
      });
    });
})();
