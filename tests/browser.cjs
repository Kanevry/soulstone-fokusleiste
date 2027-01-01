// Optional browser smoke test. Requires puppeteer-core and CHROME.
const assert = require("node:assert/strict");
const {pathToFileURL} = require("node:url");
const puppeteer = require("puppeteer-core");

async function main() {
  const browser = await puppeteer.launch({
    executablePath: process.env.CHROME,
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--lang=de-DE"],
  });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    page.on("request", r => { if (r.url().startsWith("http")) errors.push(r.url()); });
    await page.setViewport({width: 1280, height: 560});
    await page.evaluateOnNewDocument(() => {
      Object.defineProperty(navigator, "language", {value:"de-DE"});
      Object.defineProperty(navigator, "languages", {value:["de-DE", "de"]});
    });
    await page.goto(pathToFileURL("docs/index.html").href);
    const lang = () => page.evaluate(() => document.documentElement.lang);
    const body = () => page.evaluate(() => document.body.innerText);
    const capture = async name => {
      if (process.argv.includes("--capture")) {
        await page.screenshot({path: 'assets/screenshots/' + name + '.png'});
      }
    };
    assert.deepEqual(errors, []);
    assert.equal(await lang(), "en");
    const english = async () => {
      const text = await page.evaluate(() => [
        document.body.innerText,
        ...[...document.querySelectorAll("[aria-label], [placeholder], [title]")].map(
          e => [e.ariaLabel, e.placeholder, e.title].join(" "))
      ].join(" "));
      const match = /[äöüß]|\b(Karten?|Schaden|Runen|Treffer|Fluch|Skilltypen|Links|Mitte|Rechts|Wahl|Gegner|Leben|Punkte|ohne|und|oder|Ziel|fuer|Dagegen|Schild|Faust)\b/i.exec(text.replaceAll("UND·VER", "Underson"));
      if (match) throw new Error(text.slice(match.index - 50, match.index + 60));
    };
    await english();
    assert.match(await body(), /Best pick\s+Multi Cast/);
    await capture("offer");
    await page.click("summary");
    for (const [index, title] of ["Touch of Evil", "Touch of Decadence", "Touch of Wrath"].entries()) {
      await page.$eval("#card-slot-" + index, (element, value) => {
        element.value = value;
        element.dispatchEvent(new Event("input"));
      }, title);
    }
    const winner = () => page.$eval(".winner-title", el => el.textContent);
    assert.equal(await winner(), "Touch of Evil");
    await page.$eval("#hp-input", el => {
      el.value = 20;
      el.dispatchEvent(new Event("input"));
    });
    assert.equal(await winner(), "Touch of Decadence");
    await english();
    await page.reload();
    await page.focus("#tab-hud");
    await page.keyboard.press("ArrowRight");
    assert.equal(await page.$eval("#view-builds", e => e.hidden), false);
    await page.setViewport({width:1280, height:800});
    await capture("build");
    const builds = await page.$$eval("#build-select option", opts => opts.map(o => o.value));
    assert.equal(builds.length, 20);
    for (const id of builds) {
      await page.select("#build-select", id);
      await english();
    }
    await page.select("#build-select", "sentinel_siege_recurve");
    await page.type("#catalog-search", "Corrosive");
    assert.match(await page.$eval("#catalog-tbody", el => el.innerText), /Corrosive/);
    await page.select("#language", "de");
    assert.equal(await lang(), "de");
    assert.match(await body(), /Runen-Validator/);
    assert.equal(await page.$eval("#catalog-search", e => e.placeholder), "Karte oder Tag filtern …");
    await page.select("#language", "en");
    assert.equal(await page.$eval("#build-select", e => e.value), "sentinel_siege_recurve");
    assert.equal(await page.$eval("#catalog-search", e => e.value), "Corrosive");
    await page.click("#tab-hud");
    await page.click("summary");
    await page.click("#btn-preset-generalist");
    await page.click("#tab-builds");
    assert.match(await body(), /Generalist requires at least 20/);
    await page.select("#language", "de");
    assert.match(await body(), /Generalist erfordert/);
    await page.reload();
    assert.equal(await lang(), "de");
    assert.match(await body(), /Beste Wahl/);
    await page.select("#language", "en");
    await page.reload();
    assert.equal(await lang(), "en");
    await page.setViewport({width:390, height:844, isMobile:true});
    for (const language of ["en", "de"]) {
      await page.select("#language", language);
      for (const tab of ["hud", "builds"]) {
        await page.click("#tab-" + tab);
        const width = await page.evaluate(() => document.documentElement.scrollWidth);
        assert.equal(width, 390, language + " " + tab + " width " + width);
      }
    }
    await page.evaluate(() => localStorage.setItem("soulstone-fokusleiste.language", "fr"));
    await page.reload();
    assert.equal(await lang(), "en");
    await page.evaluateOnNewDocument(() => Object.defineProperty(window, "localStorage", {
      get() { throw new Error("storage denied"); }
    }));
    await page.reload();
    assert.equal(await lang(), "en");
    await page.select("#language", "de");
    assert.equal(await lang(), "de");
    assert.deepEqual(errors, []);
    console.log("Passed: de-DE, 20 builds, EN/DE, Generalist, keyboard, mobile, storage, offline.");
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
