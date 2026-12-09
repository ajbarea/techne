// YouTube Studio upload for graphe:vids, run by the Playwright MCP's browser_run_code_unsafe with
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
  const ours = CFG.channel.handle.toLowerCase();
  // a handle counts only as a whole line: a channel name or a comment can mention one
  const HANDLE_LINE = /^@[\p{L}\p{N}_.\-]+$/u;
  // with no page footer found, this many rows may be a full page: Studio's page size is not
  // documented, so the bound is low and a footer that moved fails closed
  const PAGE_ROWS = 10;
  const norm = (text) =>
    text
      .replace(/ /g, " ")
      .split("\n")
      .map((line) => line.replace(/\s+/g, " ").trim())
      .join("\n")
      .trim();
  const lines = (text) => norm(text).split("\n");

  // The handle in the avatar menu: the active account's header comes first in it.
  async function handle() {
    await page.locator("#avatar-btn").first().click();
    const menu = page
      .locator("ytd-active-account-header-renderer:visible")
      .or(page.locator("tp-yt-iron-dropdown:visible"))
      .first();
    await menu.waitFor({ state: "visible", timeout: 15000 });
    const found = lines(await menu.innerText()).find((line) => HANDLE_LINE.test(line));
    await page.keyboard.press("Escape");
    return found || "";
  }

  // After every navigation: authuser drops on a reload, and another account's menu offers
  // only "Report" where "Pin" should be.
  async function mustBeChannel() {
    const seen = await handle();
    if (seen.toLowerCase() !== ours) {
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
  // loading would read as no copies: a channel with no Shorts yet sets new_channel.
  // PAGING off for the recount after a publish: the new Short is the newest, so on page one
  async function shortTitles({ paging = true } = {}) {
    const rows = page.locator("ytcp-video-row");
    const shown = await rows
      .first()
      .waitFor({ state: "visible", timeout: 30000 })
      .then(() => true, () => false);
    if (!shown) {
      if (CFG.new_channel) return [];
      throw new Error(
        "the Shorts list showed no rows in 30 s; if the channel has no Shorts yet, " +
          'set "new_channel": true and run again'
      );
    }
    // a title on a later page would read as no copy: past one page, the count cannot be trusted
    const next = page.locator("ytcp-table-footer #navigate-after").first();
    // with no footer found (a changed page), a full page of rows counts as more to come
    const more = (await next.count())
      ? !(await next.evaluate(
          (el) => el.hasAttribute("disabled") || el.getAttribute("aria-disabled") === "true"
        ))
      : (await rows.count()) >= PAGE_ROWS;
    if (paging && more && !CFG.allow_duplicate) {
      throw new Error(
        "the Shorts list runs past one page, so a copy of the title could be on a later one; " +
          'look through every page by hand, then set "allow_duplicate": true and run again'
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
    await page.keyboard.press("ControlOrMeta+A");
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
    // from the file chooser to Done, a failure leaves a draft in Studio; after Done the Short
    // may be up, so no error from there on may read as "run again"
    let early = "";
    const dialog = page.locator("ytcp-uploads-dialog");
    const LINK = 'a[href*="youtube.com/shorts/"], a[href*="youtu.be/"]';
    const readLink = (where) =>
      where
        .locator(LINK)
        .first()
        .getAttribute("href", { timeout: 5000 })
        .catch(() => "");
    try {
      await page.getByRole("button", { name: "Create" }).first().click();
      await page.getByText("Upload videos", { exact: true }).first().click();
      const chooser = page.waitForEvent("filechooser");
      await page.locator("#select-files-button").first().click();
      await (await chooser).setFiles(CFG.file);
      log.push("file set: cancel the MCP's own pending file chooser (browser_file_upload, no paths)");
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
      // the Short's link, read from the upload dialog before Done and from whichever dialog
      // says "Video published" after it, never from the list of older Shorts under them
      early = await readLink(dialog);
    } catch (err) {
      throw new Error(
        `${err.message}. Nothing was published, but a draft of this upload may sit in Studio ` +
          "(Content): delete it there before running again"
      );
    }
    let url = "";
    try {
      await dialog.locator("#done-button").click();
      const published = page.getByText("Video published").first();
      await published.waitFor({ state: "visible", timeout: 600000 });
      const box = page
        .locator("ytcp-uploads-dialog, tp-yt-paper-dialog, ytcp-dialog")
        .filter({ has: page.getByText("Video published") })
        .last();
      url = (await readLink(box)) || early;
    } catch (err) {
      throw new Error(
        `${err.message}, after Done was pressed: the Short may be up${early ? ` at ${early}` : ""}. ` +
          "Do not upload again: look at /videos/short by hand"
      );
    }
    if (!url) {
      throw new Error("published, but no Short link was found in the dialog; copy it from Studio. Do not upload again");
    }
    log.push(`published ${CFG.visibility}: ${url}`);
    // a new Short can take a moment to reach the list: look again a few times
    let copies = 0;
    try {
      for (let i = 0; i < 5; i++) {
        if (i) await page.waitForTimeout(3000);
        await openStudio("/videos/short");
        copies = (await shortTitles({ paging: false })).filter((t) => t === title).length;
        if (copies === before + 1) break;
      }
    } catch (err) {
      throw new Error(
        // the inner error's first clause only: its own advice ("run again") does not hold here
        `published ${url} (${CFG.visibility}), but the recount failed: ${err.message.split(";")[0]}. ` +
          "Do not upload again: look at /videos/short by hand"
      );
    }
    if (copies !== before + 1) {
      throw new Error(
        `published ${url}, but the Shorts list shows ${copies} copies of "${CFG.title}", ` +
          `not ${before + 1}. Do not upload again: look at /videos/short by hand`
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
    // the video's own channel, from the player data YouTube served with the page (12-08: the
    // Short's videoDetails.channelId was its channel's id): a comment goes only on our video
    const owner = await page.evaluate(() => {
      const details = (window.ytInitialPlayerResponse || {}).videoDetails || {};
      return { video: details.videoId || "", channel: details.channelId || "" };
    });
    if (owner.channel !== CFG.channel.id || (owner.video && owner.video !== id)) {
      throw new Error(
        `video ${owner.video || id} belongs to channel ${owner.channel || "(not found on the page)"}, ` +
          `not ${CFG.channel.id}; nothing was posted`
      );
    }
    log.push(`video ${id} is on channel ${owner.channel}`);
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
    const flat = (text) => norm(text).replace(/\n/g, " ");
    // our thread holding the comment: one of its lines is our handle whole (its author), and it
    // has the comment's opening words; a thread that only mentions the handle is someone else's
    // the thread's own comment, without its replies (a reply of ours under someone else's comment
    // is not our comment); a thread with no #comment is read whole
    const mine = async () => {
      for (const thread of await page.locator("ytd-comment-thread-renderer").all()) {
        const top = thread.locator("#comment").first();
        const text = await ((await top.count()) ? top : thread).innerText();
        if (lines(text).some((l) => l.toLowerCase() === ours) && flat(text).includes(flat(first))) {
          return { thread, text };
        }
      }
      return null;
    };
    if (await mine()) {
      log.push("the comment is already posted");
    } else {
      await box.first().click();
      const input = page.locator("#contenteditable-root").first();
      await input.click();
      const rows = CFG.comment.split("\n");
      for (let i = 0; i < rows.length; i++) {
        if (i) await page.keyboard.press("Shift+Enter");
        if (rows[i]) await page.keyboard.type(rows[i]);
      }
      await page.locator("#submit-button").first().click();
      for (let i = 0; i < 60 && !(await mine()); i++) await page.waitForTimeout(500);
      if (!(await mine())) throw new Error("the comment did not appear under our handle in 30 s");
      log.push("comment posted");
    }
    // the pin badge is a line of its own: a comment that says "pinned by" is not pinned
    const badge = (text) => lines(text).find((l) => /^pinned by @/i.test(l)) || "";
    const pinned = async () => badge(((await mine()) || {}).text || "") !== "";
    if (!(await pinned())) {
      await (await mine()).thread.locator("#action-menu button").first().click();
      await page.locator("tp-yt-iron-dropdown:visible").getByText("Pin", { exact: true }).first().click();
      // a JS element.click() on #confirm-button did nothing on 12-08; Playwright's click works
      await page.locator("yt-confirm-dialog-renderer:visible").getByRole("button", { name: "Pin" }).click();
      for (let i = 0; i < 50 && !(await pinned()); i++) await page.waitForTimeout(200);
    }
    const text = ((await mine()) || {}).text || "";
    const pinnedBy = badge(text).replace(/^pinned by /i, "").replace(/\.+$/, "");
    if (pinnedBy.toLowerCase() !== ours) {
      throw new Error(`the thread does not read "Pinned by ${CFG.channel.handle}": ${JSON.stringify(text.slice(0, 200))}`);
    }
    log.push(`pinned by ${CFG.channel.handle}`);
    return { step: "comment", pinned: true, log };
  }

  const steps = { check, upload, comment };
  return await steps[CFG.step]();
}
