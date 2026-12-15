"use strict";
const byId = (id) => document.getElementById(id);
const arrow =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M2 12h19m-7-7 7 7-7 7"/></svg>';
function scene(mode, canvas = byId("scene")) {
  const c = canvas.getContext("2d");
  let seed = mode === 3 ? 937 : 617;
  function rand() {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  }
  function rect(x, y, w, h, color) {
    c.fillStyle = color;
    c.fillRect(Math.floor(x), Math.floor(y), w, h);
  }
  const sky =
    mode === 3
      ? ["#191b19", "#2b3533", "#385052", "#596e69", "#869583", "#adb69e", "#e7d2ab"]
      : ["#191b19", "#2c302c", "#44483f", "#63665d", "#989b87", "#c1c3ac", "#e0dfc1"];
  const night = mode === 2;
  for (let y = 0; y < 96; y++)
    for (let x = 0; x < 300; x++) {
      let f = (y - 5) / (night ? 26 : 14) + 0.5 * Math.sin(x / 54);
      const p = f + (((x % 2) * 2 + (y % 2 ? 1 : 0) + 2 * (y % 2)) % 4) / 4 + rand() * 0.32;
      rect(x, y, 1, 1, sky[Math.max(0, Math.min(6, Math.floor(p)))]);
    }
  for (let i = 0; i < (night ? 88 : 21); i++) rect(rand() * 299, rand() * 25, 1, 1, "#dcdac2");
  const sunX = mode === 1 ? 101 : mode === 3 ? 148 : 197,
    sunY = night ? 29 : mode === 1 ? 53 : 43,
    rad = night ? 13 : 24;
  for (let y = -rad; y <= rad; y++) {
    let dx = Math.round(Math.sqrt(rad * rad - y * y));
    rect(
      sunX - dx,
      sunY + y,
      2 * dx + 1,
      1,
      night ? "#ffe5b8" : mode === 3 ? "#ffc565" : y < -8 ? "#ff8146" : y < 10 ? "#ff672d" : "#ed4e16",
    );
  }
  for (let i = 0; i < 30; i++) {
    let x = rand() * 300,
      y = 27 + rand() * 38,
      w = 3 + rand() * 23;
    if (Math.abs(x - sunX) < rad + 17 && y < sunY + 10) continue;
    rect(x, y, Math.round(w), 1, rand() < 0.6 ? "#aaa996" : "#c3c0aa");
  }
  function ridge(points, col, noise, light) {
    let s = 0,
      r = 0;
    for (let x = 0; x < 300; x++) {
      if (x > points[s + 1][0]) s++;
      const [x0, y0] = points[s],
        [x1, y1] = points[s + 1];
      r = (r + rand() - 0.5) * 0.81;
      const y = Math.floor(y0 + ((y1 - y0) * (x - x0)) / (x1 - x0) + r * noise);
      rect(x, y, 1, 96 - y, col);
      if (light) for (let k = 0; k < 15; k++) if (rand() < 0.43 - k / 33) rect(x, y + k, 1, 1, light);
    }
  }
  ridge(
    [
      [0, 56],
      [17, 46],
      [38, 54],
      [70, 32],
      [85, 44],
      [97, 42],
      [122, 54],
      [141, 46],
      [168, 60],
      [182, 58],
      [215, 68],
      [238, 43],
      [270, 61],
      [300, 38],
    ],
    "#797b6b",
    2.4,
    "#aaa996",
  );
  ridge(
    [
      [0, 46],
      [31, 55],
      [49, 49],
      [89, 65],
      [128, 56],
      [149, 64],
      [175, 67],
      [211, 61],
      [219, 53],
      [228, 54],
      [260, 34],
      [300, 57],
    ],
    "#464b42",
    2.2,
    "#61675a",
  );
  ridge(
    [
      [0, 65],
      [28, 55],
      [62, 62],
      [94, 72],
      [123, 68],
      [159, 79],
      [208, 69],
      [249, 58],
      [272, 55],
      [300, 51],
    ],
    "#31362f",
    1.8,
    "#52584b",
  );
  function fir(x, y, h) {
    for (let i = 0; i < h; i++) {
      let w = Math.floor(i * 0.18 * (i % 4 ? 1 : 0.6) + rand() * 0.93);
      rect(x - w, y - h + i, 2 * w + 1, 1, "#191b19");
    }
  }
  for (let x = 0; x < 300; x += 1 + Math.floor(rand() * 3)) {
    let depth = Math.abs(153 - x) / 153;
    let y = Math.max(59, 89 - 26 * depth * depth + Math.sin(x / 15) * 2);
    rect(x, y, 4, 50, "#191b19");
    fir(x, y + 3, Math.floor(4 + rand() * (3 + 18 * Math.pow(depth, 3))));
  }
  for (let [x, y, h] of [
    [13, 74, 46],
    [38, 77, 29],
    [264, 75, 32],
    [289, 71, 47],
    [248, 77, 22],
  ])
    fir(x, y, h);
  for (let [x, y] of [
    [126, 28],
    [138, 22],
    [145, 30],
  ]) {
    rect(x, y, 2, 1, "#191b19");
    rect(x + 2, y + 1, 2, 1, "#191b19");
    rect(x + 4, y, 2, 1, "#191b19");
  }
}
