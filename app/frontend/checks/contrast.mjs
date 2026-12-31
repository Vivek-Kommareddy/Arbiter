/* The contrast of every piece of text against what is really painted behind it, glass and colour field included.

   A checker that reads the style sheet cannot do this: the background is a blur of a painted picture. So the page is
   painted twice, with its text and without it, and each text colour is compared with the pixels behind the words. The
   colour field stands still while this runs. The value kept for each text is its 10th percentile over the pixels
   behind it, so a one-pixel edge does not decide and a bright patch under a word does. */

/** Returns the texts whose contrast is under the limit: 4.5, or 3 for large text. `page` must be settled. */
export async function contrast(page, blank) {
  const box = await page.evaluate(() => ({ w: innerWidth, h: innerHeight }));
  const texts = await page.evaluate(() => {
    const out = [], seen = new Set(), over = document.querySelector("dialog:modal");      // under an open dialog nothing is read
    const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    while (walk.nextNode()) {
      const n = walk.currentNode, el = n.parentElement;
      if (!n.textContent.trim() || !el || !el.checkVisibility() || (over && !over.contains(el)) || el.closest("script,style,noscript,option,[aria-hidden='true'],:disabled,[aria-disabled='true']")) continue;
      const s = getComputedStyle(el);
      if (s.visibility === "hidden" || s.display === "none" || parseFloat(s.fontSize) === 0) continue;
      range.selectNodeContents(n);
      const r = [...range.getClientRects()].filter((r) => r.width > 2 && r.height > 4)[0];
      if (!r || r.left < 0 || r.top < 0 || r.right > innerWidth || r.bottom > innerHeight) continue;
      let cut = false;       // scrolled out of its list
      for (let p = el.parentElement; p && !cut; p = p.parentElement) if (/auto|scroll|hidden|clip/.test(getComputedStyle(p).overflowY + getComputedStyle(p).overflowX)) { const q = p.getBoundingClientRect(); cut = r.top < q.top || r.bottom > q.bottom + 1 || r.left < q.left - 1 || r.right > q.right + 1; }
      if (cut) continue;
      const mid = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      if (!mid || !(el.contains(mid) || mid.contains(el))) continue;       // under another pane
      let alpha = 1;
      for (let p = el; p; p = p.parentElement) alpha *= parseFloat(getComputedStyle(p).opacity);
      const svg = el instanceof SVGElement;
      const key = [Math.round(r.left), Math.round(r.top), n.textContent].join();
      if (seen.has(key)) continue;
      seen.add(key);
      const clip = s.webkitTextFillColor;
      out.push({ text: n.textContent.trim().slice(0, 60), color: svg ? s.fill : clip || s.color, alpha, size: parseFloat(s.fontSize), weight: +s.fontWeight || 400,
        at: el.tagName.toLowerCase() + (typeof el.className === "string" && el.className ? "." + el.className.trim().split(/\s+/).join(".") : ""), r: [r.left, r.top, r.width, r.height] });
    }
    return out;
  });
  const hide = await page.addStyleTag({ content: "*,*::before,*::after{color:transparent!important;-webkit-text-fill-color:transparent!important;text-shadow:none!important;caret-color:transparent!important;transition:none!important}svg text{fill:transparent!important}" });
  const png = (await page.screenshot({ animations: "disabled" })).toString("base64");
  await hide.evaluate((n) => n.remove());
  return blank.evaluate(async ({ png, texts, box }) => {
    const img = new Image();
    await new Promise((ok) => { img.onload = ok; img.src = "data:image/png;base64," + png; });
    const c = document.createElement("canvas"); c.width = img.width; c.height = img.height;
    const g = c.getContext("2d", { willReadFrequently: true }); g.drawImage(img, 0, 0);
    const k = img.width / box.w, lin = (v) => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    const lum = (r, gg, b) => 0.2126 * lin(r) + 0.7152 * lin(gg) + 0.0722 * lin(b);
    const probe = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
    const rgba = (s) => { probe.clearRect(0, 0, 1, 1); probe.fillStyle = "#000"; probe.fillStyle = s; probe.fillRect(0, 0, 1, 1); const m = /rgba?\(([^)]+)\)/.exec(s); if (m) { const p = m[1].split(/[ ,/]+/).map(Number); return [p[0], p[1], p[2], p[3] ?? 1]; } const mm = /color\(srgb ([^)]+)\)/.exec(s); if (mm) { const p = mm[1].split(/[ /]+/).map(Number); return [p[0] * 255, p[1] * 255, p[2] * 255, p[3] ?? 1]; } const d = probe.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], 1]; };
    const low = [];
    let least = 99;
    for (const t of texts) {
      const [x, y, w, h] = t.r.map((v) => Math.round(v * k));
      const d = g.getImageData(x, y, Math.max(1, w), Math.max(1, h)).data, [r, gg, b, a0] = rgba(t.color), a = a0 * t.alpha;
      if (a === 0) continue;
      const ratios = [];
      for (let i = 0; i < d.length; i += 4 * 7) {
        const back = lum(d[i], d[i + 1], d[i + 2]), front = lum(r * a + d[i] * (1 - a), gg * a + d[i + 1] * (1 - a), b * a + d[i + 2] * (1 - a));
        ratios.push((Math.max(back, front) + 0.05) / (Math.min(back, front) + 0.05));
      }
      ratios.sort((p, q) => p - q);
      const got = ratios[Math.floor(ratios.length * 0.1)], need = t.size >= 24 || (t.size >= 18.66 && t.weight >= 700) ? 3 : 4.5;
      if (need === 4.5) least = Math.min(least, got);
      if (got < need) low.push({ text: t.text, at: t.at, ratio: +got.toFixed(2), need, size: t.size, color: t.color });
    }
    return { checked: texts.length, least: +least.toFixed(2), low };
  }, { png, texts, box });
}
