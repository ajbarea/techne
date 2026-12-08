// YouTube Studio upload for graphe:vids, run by the Playwright MCP's browser_run_code with
// `filename` (which evaluates "(" + this file + ")", so it holds one function expression and
// nothing after it). This template does nothing alone: studio_upload.py fills in CONFIG and
// writes the file to run. Each step opens its page with ?authuser=, then reads the channel handle from the
// avatar menu and refuses to touch anything when it is not the configured one.
async (page) => {
  const CFG = /*CONFIG*/ null;
  if (!CFG) throw new Error("fill this in with studio_upload.py; the template does nothing alone");
  const log = [];
  const account = encodeURIComponent(CFG.channel.account);
  const studio = (path) =>
    `https://studio.youtube.com/channel/${CFG.channel.id}${path}?authuser=${account}`;
  // the configured handle, whole: '@ajbarea' must not match '@AJBarea-l6s'
  const handleRe = new RegExp(
    CFG.channel.handle.replace(/\./g, "\\.") + "(?![\\p{L}\\p{N}_-]|\\.[\\p{L}\\p{N}_])",
    "iu"
  );
  const HANDLE_IN_TEXT = /@[\p{L}\p{N}_.\-]+/u;
  const norm = (text) =>
    text
      .replace(/ /g, " ")
      .split("\n")
      .map((line) => line.replace(/\s+/g, " ").trim())
      .join("\n")
      .trim();

  // The handle in the avatar menu: the active account's header comes first in it.
  async function handle() {
    await page.locator("#avatar-btn").first().click();
    const menu = page
      .locator("ytd-active-account-header-renderer:visible")
      .or(page.locator("tp-yt-iron-dropdown:visible"))
      .first();
    await menu.waitFor({ state: "visible", timeout: 15000 });
    const found = (await menu.innerText()).match(HANDLE_IN_TEXT);
    await page.keyboard.press("Escape");
    return found ? found[0] : "";
  }

  // After every navigation: authuser drops on a reload, and another account's menu offers
  // only "Report" where "Pin" should be.
  async function mustBeChannel() {
    const seen = await handle();
    if (seen.toLowerCase() !== CFG.channel.handle.toLowerCase()) {
      throw new Error(
        `wrong channel: the avatar menu shows ${seen || "no handle"}, not ${CFG.channel.handle}; ` +
          `nothing was changed. Open the page with authuser=${CFG.channel.account} and run again.`
      );
    }
    log.push(`channel ${seen}`);
  }

  async function openStudio(path) {
    await page.goto(studio(path), { waitUntil: "domcontentloaded" });
    if (!page.url().includes(`/channel/${CFG.channel.id}`)) {
      throw new Error(`Studio opened ${page.url()}, not channel ${CFG.channel.id}; nothing was changed`);
    }
    await mustBeChannel();
  }

  // The first page of the Shorts list, newest first. An empty list throws, since a list still
  // loading would read as no copies: a channel with no Shorts yet sets allow_duplicate.
  async function shortTitles() {
    const rows = page.locator("ytcp-video-row");
    const shown = await rows
      .first()
      .waitFor({ state: "visible", timeout: 30000 })
      .then(() => true, () => false);
    if (!shown) {
      if (CFG.allow_duplicate) return [];
      throw new Error(
        "the Shorts list showed no rows in 30 s; if the channel has no Shorts yet, " +
          'set "allow_duplicate": true and run again'
      );
    }
    const titles = [];
    for (const row of await rows.all()) {
      const title = row.locator("#video-title").first();
      titles.push(norm(await ((await title.count()) ? title : row).innerText()).split("\n")[0]);
    }
    return titles;
  }

  // A rich-text box: select all, clear, then type line by line with Shift+Enter between lines.
  async function fillBox(box, text) {
    await box.click();
    await page.keyboard.press("Control+A");
    await page.keyboard.press("Backspace");
    const lines = text.split("\n");
    for (let i = 0; i < lines.length; i++) {
      if (i) await page.keyboard.press("Shift+Enter");
      if (lines[i]) await page.keyboard.type(lines[i]);
    }
    const back = norm(await box.innerText());
    if (back !== norm(text)) {
      throw new Error(`the box reads back ${JSON.stringify(back)}, not ${JSON.stringify(norm(text))}`);
    }
  }

  async function setRadio(name) {
    const radio = page.locator(`tp-yt-paper-radio-button[name="${name}"]`).first();
    await radio.click({ force: true });
    for (let i = 0; i < 30; i++) {
      if ((await radio.getAttribute("aria-checked")) === "true") return log.push(`${name} checked`);
      await page.waitForTimeout(100);
    }
    throw new Error(`${name} did not take: aria-checked is ${await radio.getAttribute("aria-checked")}`);
  }

  async function check() {
    await openStudio("/videos/short");
    const titles = await shortTitles();
    const copies = titles.filter((t) => t === norm(CFG.title)).length;
    return { step: "check", titles, copies, log };
  }

  async function upload() {
    await openStudio("/videos/short");
    const title = norm(CFG.title);
    const before = (await shortTitles()).filter((t) => t === title).length;
    if (before && !CFG.allow_duplicate) {
      throw new Error(`"${CFG.title}" is already on the channel ${before} time(s); nothing was uploaded`);
    }
    await page.getByRole("button", { name: "Create" }).first().click();
    await page.getByText("Upload videos", { exact: true }).first().click();
    const chooser = page.waitForEvent("filechooser");
    await page.locator("#select-files-button").first().click();
    await (await chooser).setFiles(CFG.file);
    log.push("file set: cancel the MCP's own pending file chooser (browser_file_upload, no paths)");
    const dialog = page.locator("ytcp-uploads-dialog");
    const titleBox = dialog.locator("#title-textarea #textbox");
    await titleBox.waitFor({ state: "visible", timeout: 120000 });
    await fillBox(titleBox, CFG.title);
    await fillBox(dialog.locator("#description-textarea #textbox"), CFG.description);
    log.push("title and description read back as written");
    for (const name of CFG.radios) await setRadio(name);
    for (let i = 0; i < 3; i++) {
      await dialog.locator("#next-button").click();
      await page.waitForTimeout(800);
    }
    await setRadio(CFG.visibility);
    // the Short's link, read from the upload dialog before Done and from whichever dialog says
    // "Video published" after it, never from the list of older Shorts under them
    const LINK = 'a[href*="youtube.com/shorts/"], a[href*="youtu.be/"]';
    const readLink = (where) =>
      where
        .locator(LINK)
        .first()
        .getAttribute("href", { timeout: 5000 })
        .catch(() => "");
    const early = await readLink(dialog);
    await dialog.locator("#done-button").click();
    const published = page.getByText("Video published").first();
    await published.waitFor({ state: "visible", timeout: 600000 });
    const box = page
      .locator("ytcp-uploads-dialog, tp-yt-paper-dialog, ytcp-dialog")
      .filter({ has: page.getByText("Video published") })
      .last();
    const url = (await readLink(box)) || early;
    if (!url) throw new Error("published, but no Short link was found in the dialog; copy it from Studio");
    log.push(`published ${CFG.visibility}: ${url}`);
    // a new Short can take a moment to reach the list: look again a few times
    let copies = 0;
    for (let i = 0; i < 5; i++) {
      if (i) await page.waitForTimeout(3000);
      await openStudio("/videos/short");
      copies = (await shortTitles()).filter((t) => t === title).length;
      if (copies === before + 1) break;
    }
    if (copies !== before + 1) {
      throw new Error(
        `published ${url}, but the Shorts list shows ${copies} copies of "${CFG.title}", ` +
          `not ${before + 1}: look at /videos/short by hand before uploading again`
      );
    }
    return { step: "upload", url, copies, log };
  }

  async function comment() {
    const id = (CFG.url.match(/(?:shorts\/|v=|youtu\.be\/)([\w-]{6,})/) || [])[1];
    if (!id) throw new Error(`no video id in ${CFG.url}`);
    await page.goto(`https://www.youtube.com/watch?v=${id}&authuser=${account}`, {
      waitUntil: "domcontentloaded",
    });
    await mustBeChannel();
    const box = page.locator("#simplebox-placeholder");
    for (let i = 0; i < 30 && !(await box.count()); i++) {
      await page.mouse.wheel(0, 800);
      await page.waitForTimeout(500);
    }
    // existing comments load after the box: give them time, so a rerun never posts twice
    await page
      .locator("ytd-comment-thread-renderer")
      .first()
      .waitFor({ state: "attached", timeout: 8000 })
      .catch(() => log.push("no comments loaded in 8 s; taking the video to have none"));
    // the first line's opening words, which YouTube shows as typed (a long link may be shortened)
    const first = (CFG.comment.split("\n").find((line) => line.trim()) || "").trim().slice(0, 40);
    if (!first) throw new Error("the comment is empty");
    const mine = page
      .locator("ytd-comment-thread-renderer")
      .filter({ hasText: handleRe })
      .filter({ hasText: first });
    if (await mine.count()) {
      log.push("the comment is already posted");
    } else {
      await box.first().click();
      const input = page.locator("#contenteditable-root").first();
      await input.click();
      const lines = CFG.comment.split("\n");
      for (let i = 0; i < lines.length; i++) {
        if (i) await page.keyboard.press("Shift+Enter");
        if (lines[i]) await page.keyboard.type(lines[i]);
      }
      await page.locator("#submit-button").first().click();
      await mine.first().waitFor({ state: "visible", timeout: 30000 });
      log.push("comment posted");
    }
    const thread = mine.first();
    const pinned = () => thread.innerText().then((t) => /pinned by/i.test(t));
    if (!(await pinned())) {
      await thread.locator("#action-menu button").first().click();
      await page.locator("tp-yt-iron-dropdown:visible").getByText("Pin", { exact: true }).first().click();
      // a JS element.click() on #confirm-button did nothing on 12-08; Playwright's click works
      await page.locator("yt-confirm-dialog-renderer:visible").getByRole("button", { name: "Pin" }).click();
      for (let i = 0; i < 50 && !(await pinned()); i++) await page.waitForTimeout(200);
    }
    const text = await thread.innerText();
    const pinnedBy = ((text.match(/pinned by (@[\p{L}\p{N}_.-]+)/iu) || [])[1] || "").replace(
      /\.+$/,
      ""
    );
    if (pinnedBy.toLowerCase() !== CFG.channel.handle.toLowerCase()) {
      throw new Error(`the thread does not read "Pinned by ${CFG.channel.handle}": ${JSON.stringify(text.slice(0, 200))}`);
    }
    log.push(`pinned by ${CFG.channel.handle}`);
    return { step: "comment", pinned: true, log };
  }

  const steps = { check, upload, comment };
  return await steps[CFG.step]();
}
