// Runs a generated studio_upload step the way the Playwright MCP's browser_run_code_unsafe does
// (vm.runInContext("(" + code + ")") with `page`), against stand-in Studio and watch pages
// served by page routes. Prints {result} or {error}, plus what the stand-in pages saw.
// Usage: node studio_harness.js PLAYWRIGHT_PACKAGE STEP.js HANDLE_SHOWN [TITLE_ALREADY_UP] [FAULT]
//        [OWNER_CHANNEL_ID]
// FAULT makes the stand-in misbehave as YouTube might: noshift (Shift+Enter adds no line break),
// stuckradio (the AI-use radio ignores clicks), double (one publish lists twice), nopin (the pin
// confirm does nothing), lazy (the comment is already posted and pinned, and its thread loads
// 1.5 s after the page), sibling (a channel whose handle starts with ours already left the same
// comment), pubdialog (Done closes the upload dialog and "Video published" opens in a dialog
// of its own), mention (the avatar menu's name line mentions @ajbarea while the handle line shows
// HANDLE_SHOWN), stranger (another channel already left a comment reading "@ajbarea Hi."),
// otherowner (the video belongs to another channel), noowner (the page names no channel),
// othervideo (the page served is another video's), paged (the Shorts list has a next page),
// reply (@someone's comment "Hi?" holds our reply "Hi."), nofooter (the list has no page footer),
// full (no page footer and twelve rows), crosspage (the next-page button turns on once the list
// holds two rows, as a publish onto a full page does), stucktitle (the title box ignores typing),
// switch (after the publish, the avatar menu shows another account, as a dropped authuser does).
const vm = require("vm");
const fs = require("fs");
const [pkg, stepFile, shown, existing, fault, ownerId] = process.argv.slice(2);
const owner =
  fault === "otherowner" ? "UC" + "b".repeat(22) : fault === "noowner" ? "" : ownerId || "";
const { chromium } = require(pkg);

// The Shorts list holds an older Short and TITLE_ALREADY_UP; "NONE" leaves it empty.
const older = existing === "NONE" ? [] : ["An older Short", ...(existing ? [existing] : [])];
if (fault === "full") for (let i = 0; i < 11; i++) older.push(`Short ${i}`);
const state = { titles: older, creates: 0, files: [], comments: [], pins: 0 };
const preposted = fault === "lazy" ? [{ text: "Hi.", pinned: true }] : [];
// the sibling's handle: ours plus '-l6s', or for a handle with a dot, the dot read as any letter
const sibling = shown.includes(".") ? shown.replace(".", "x") : shown + "-l6s";
if (fault === "sibling") state.comments.push({ text: "Hi.", pinned: false, author: sibling });
if (fault === "stranger") state.comments.push({ text: "@ajbarea Hi.", pinned: false, author: "@someone" });
if (fault === "reply") state.comments.push({ text: "Hi?", pinned: false, author: "@someone", reply: "Hi." });

const menu = () => `
<button id="avatar-btn" onclick="document.getElementById('menu').style.display='block'">me</button>
<tp-yt-iron-dropdown id="menu" style="display:none">
  <ytd-active-account-header-renderer><div>${fault === "mention" ? "Fan of @ajbarea" : "Someone"}</div><div>${fault === "switch" && state.published ? "@AJBarea-l6s" : shown}</div></ytd-active-account-header-renderer>
</tp-yt-iron-dropdown>
<script>
document.addEventListener('keydown', e => { if (e.key === 'Escape') for (const d of document.querySelectorAll('tp-yt-iron-dropdown')) d.style.display = 'none'; });
function radio(el) {
  if (${JSON.stringify(fault === "stuckradio")} && el.getAttribute('name') === 'VIDEO_HAS_ALTERED_CONTENT_YES') return;
  for (const r of document.querySelectorAll('[data-group="' + el.dataset.group + '"]')) r.setAttribute('aria-checked', 'false');
  el.setAttribute('aria-checked', 'true');
}
function post(path, body) { return fetch(path, { method: 'POST', body: JSON.stringify(body) }); }
</script>`;

const radios = (group, names) =>
  names
    .map((n) => `<tp-yt-paper-radio-button name="${n}" data-group="${group}" aria-checked="false" onclick="radio(this)">${n}</tp-yt-paper-radio-button>`)
    .join("");

const studio = () => `<!doctype html><html><body>${menu()}
<div id="rows">${state.titles.map((t, i) => `<ytcp-video-row><div id="video-title">${t}</div><a href="https://youtube.com/shorts/OLDSHORT${i}xx">view</a></ytcp-video-row>`).join("")}</div>
${fault === "nofooter" || fault === "full" ? "" : `<ytcp-table-footer><ytcp-icon-button id="navigate-after" ${fault === "paged" || (fault === "crosspage" && state.titles.length >= 2) ? "" : 'aria-disabled="true"'}>next</ytcp-icon-button></ytcp-table-footer>`}
<button onclick="post('/__create', {}); document.getElementById('cm').style.display='block'">Create</button>
<div id="cm" style="display:none"><div onclick="document.getElementById('picker').style.display='block'">Upload videos</div></div>
<div id="picker" style="display:none">
  <button id="select-files-button" onclick="document.getElementById('file').click()">Select files</button>
  <input type="file" id="file" style="display:none" onchange="post('/__file', {name: this.files[0].name}); document.getElementById('d').style.display='block'">
</div>
<ytcp-uploads-dialog id="d" style="display:none">
  <div id="title-textarea"><div id="textbox" contenteditable="${fault === "stucktitle" ? "false" : "true"}">file name</div></div>
  <div id="description-textarea"><div id="textbox" contenteditable="true"
    onkeydown="if (${JSON.stringify(fault === "noshift")} && event.key === 'Enter') event.preventDefault()"></div></div>
  ${radios("kids", ["VIDEO_MADE_FOR_KIDS_MFK", "VIDEO_MADE_FOR_KIDS_NOT_MFK"])}
  ${radios("ai", ["VIDEO_HAS_ALTERED_CONTENT_YES", "VIDEO_HAS_ALTERED_CONTENT_NO"])}
  ${radios("paid", ["VIDEO_PAID_PRODUCT_PLACEMENT_YES", "VIDEO_PAID_PRODUCT_PLACEMENT_NO"])}
  ${radios("vis", ["PRIVATE", "UNLISTED", "PUBLIC"])}
  <button id="next-button">Next</button>
  <button id="done-button" onclick="done()">Publish</button>
  <div id="pub" style="display:none">Video published <a href="https://youtube.com/shorts/abcdefghijk">link</a></div>
</ytcp-uploads-dialog>
<tp-yt-paper-dialog id="pub2" style="display:none">Video published <a href="https://youtube.com/shorts/abcdefghijk">link</a></tp-yt-paper-dialog>
<script>
function done() {
  const q = s => document.querySelector(s);
  post('/__publish', {
    title: q('#title-textarea #textbox').innerText,
    description: q('#description-textarea #textbox').innerText,
    checked: [...document.querySelectorAll('[aria-checked="true"]')].map(r => r.getAttribute('name')),
  }).then(() => {
    if (${JSON.stringify(fault === "pubdialog")}) { q('#d').remove(); q('#pub2').style.display = 'block'; }
    else q('#pub').style.display = 'block';
  });
}
</script></body></html>`;

const watch = (video) => `<!doctype html><html><body>${menu()}
${owner ? `<script>window.ytInitialPlayerResponse = ${JSON.stringify({ videoDetails: { videoId: fault === "othervideo" ? "zzzzzzzzzzz" : video, channelId: owner } })};</script>` : ""}
<div id="simplebox-placeholder" onclick="document.getElementById('contenteditable-root').style.display='block'">Add a comment</div>
<div id="contenteditable-root" contenteditable="true" style="display:none"></div>
<button id="submit-button" onclick="submit()">Comment</button>
<div id="threads">${state.comments.map((c, i) => thread(c, i)).join("")}</div>
<script>setTimeout(() => document.getElementById('threads').insertAdjacentHTML('beforeend', ${JSON.stringify(preposted.map((c, i) => thread(c, i)).join(""))}), 1500);</script>
<tp-yt-iron-dropdown id="am" style="display:none"><div onclick="document.getElementById('cf').style.display='block'">Pin</div></tp-yt-iron-dropdown>
<yt-confirm-dialog-renderer id="cf" style="display:none"><button onclick="pin()">Pin</button></yt-confirm-dialog-renderer>
<script>
function submit() {
  const text = document.getElementById('contenteditable-root').innerText;
  post('/__comment', { text }).then(() => {
    document.getElementById('threads').insertAdjacentHTML('beforeend', ${JSON.stringify(thread({ text: "TEXT", pinned: false }, 0))}.replace('TEXT', text));
  });
}
function pin() {
  if (${JSON.stringify(fault === "nopin")}) { document.getElementById('cf').style.display = 'none'; return; }
  post('/__pin', {}).then(() => {
    window.tgt.querySelector('#comment').insertAdjacentHTML('afterbegin', '<span>Pinned by ' + window.tgt.dataset.author + '</span>');
    document.getElementById('cf').style.display = 'none';
  });
}
</script></body></html>`;

function thread(c, i) {
  const author = c.author || shown;
  const reply = c.reply ? `<div id="replies"><div class="author">${shown}</div><div>${c.reply}</div></div>` : "";
  return `<ytd-comment-thread-renderer data-author="${author}"><div id="comment">${c.pinned ? `<span>Pinned by ${author}</span>` : ""}<div class="author">${author}</div><div>${c.text}</div></div>${reply}<div id="action-menu"><button onclick="window.tgt = this.closest('ytd-comment-thread-renderer'); document.getElementById('am').style.display='block'">...</button></div></ytd-comment-thread-renderer>`;
}

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const visits = [];
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    const body = route.request().postData();
    const data = body ? JSON.parse(body) : {};
    if (url.pathname === "/__create") state.creates++;
    else if (url.pathname === "/__file") state.files.push(data.name);
    else if (url.pathname === "/__publish") {
      state.titles.push(data.title);
      if (fault === "double") state.titles.push(data.title);
      state.published = data;
    } else if (url.pathname === "/__comment") state.comments.push({ text: data.text, pinned: false });
    else if (url.pathname === "/__pin") state.pins++;
    else {
      visits.push(url.href);
      const html =
        url.hostname === "studio.youtube.com" ? studio() : watch(url.searchParams.get("v"));
      return route.fulfill({ contentType: "text/html", body: html });
    }
    return route.fulfill({ contentType: "application/json", body: "{}" });
  });
  const context = vm.createContext({ page });
  const fn = vm.runInContext("(" + fs.readFileSync(stepFile, "utf8") + ")", context);
  let out;
  try {
    out = { result: await fn(page) };
  } catch (e) {
    out = { error: String(e.message || e) };
  }
  out.state = state;
  out.visits = visits;
  await browser.close();
  process.stdout.write(JSON.stringify(out));
})();
