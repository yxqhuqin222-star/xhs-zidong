const fs = await import("node:fs/promises");
const pathModule = await import("node:path");
const leasePath = pathModule.join(pathModule.dirname(input.stage), "logs", "browser-sync.lease");

async function open(url, ready, argument) {
  await page.goto(url, { waitUntil: "commit", timeout: 12000 });
  await page.waitForFunction(ready, argument, { timeout: 14000 });
}

async function readProfile(username) {
  await open("https://www.instagram.com/" + username + "/", user => {
    const main = document.querySelector("main");
    if (!main || !location.pathname.toLowerCase().startsWith("/" + user.toLowerCase() + "/")) return false;
    return main.querySelector('a[href*="/p/"],a[href*="/reel/"]') ||
      /(?:^|\n)0\s*(帖子|posts)(?:\s|$)|这里空荡荡|No posts yet/i.test(main.innerText);
  }, username);
  return page.evaluate(() => Array.from(document.querySelectorAll('main a[href*="/p/"],main a[href*="/reel/"]'),
    a => ({ path: new URL(a.href).pathname, alt: a.querySelector("img")?.alt || "" })));
}

async function readMedia() {
  return page.evaluate(() => {
    const main = document.querySelector("main");
    const time = main.querySelector("time[datetime]");
    const details = time?.parentElement?.parentElement?.parentElement;
    const lines = (details?.innerText || "").split("\n").map(line => line.trim()).filter(Boolean);
    const caption = lines.slice(lines.indexOf(time.innerText.trim()) + 1).join("\n");
    const share = main.querySelector('[aria-label^="分享"][aria-label$="的帖子"],[aria-label^="Share "]');
    const author = main.querySelector('time[datetime]')?.parentElement?.parentElement
      ?.querySelector('a[href]')?.getAttribute("href")?.match(/^\/([\w.]+)\/$/)?.[1] ||
      share?.getAttribute("aria-label")?.match(/^分享([\w.]+)的帖子$/)?.[1];
    const image = [...main.querySelectorAll("img")].find(i => /^(Photo|Image) /i.test(i.alt) && !i.closest('a[href*="/p/"]'));
    const list = image?.closest("li")?.parentElement;
    const media = list?.parentElement?.parentElement?.parentElement ||
      (image ? image.parentElement : null);
    const next = media?.querySelector('button[aria-label="下一步"],button[aria-label="Next"]');

    const items = list ? Array.from(list.querySelectorAll("li"), li => {
      const img = li.querySelector("img");
      return li.querySelector("video") ? null : img?.currentSrc || img?.src || null;
    }).filter(Boolean) : (image ? [image.currentSrc || image.src] : []);
    return { author, caption, date: time.dateTime, items, next: Boolean(next), video: Boolean(main.querySelector("video")) };
  });
}

async function readPost(path, cutoff) {
  const shortcode = path.split("/").filter(Boolean).at(-1);
  await open("https://www.instagram.com" + path, code =>
    location.pathname.split("/").filter(Boolean).at(-1) === code &&
    Boolean(document.querySelector("main time[datetime],main video")), shortcode);
  if (!await page.evaluate(() => Boolean(document.querySelector("main time[datetime]")))) {
    await page.waitForFunction(() => document.querySelector("main time[datetime]"), undefined, { timeout: 10000 });
  }
  let post = await readMedia();
  if (!Number.isFinite(Date.parse(post.date))) throw Error("无法确认原帖发布时间");
  if (cutoff && Date.parse(post.date) <= Date.parse(cutoff)) return { old: true };
  const images = new Map();
  for (let index = 0; ; index++) {
    for (const url of post.items) {
      const source = new URL(url);
      if (source.protocol !== "https:" || !/(^|\.)(cdninstagram\.com|fbcdn\.net)$/.test(source.hostname)) {
        throw Error("图片来源无法验证");
      }
      images.set(source.pathname, url);
    }
    if (!post.next) break;
    if (index >= 19) throw Error("轮播未读完");
    const nextButton = 'main button[aria-label="下一步"],main button[aria-label="Next"]';
    const previous = await page.evaluate(() => document.querySelector("main ul")?.style.transform);
    await page.click("loc=css:" + nextButton);
    await page.waitForFunction(({ previous, nextButton }) => !document.querySelector(nextButton) ||
      document.querySelector("main ul")?.style.transform !== previous,
    { previous, nextButton }, { timeout: 5000 });
    post = await readMedia();
  }
  if (!images.size) {
    if (post.video) return { video: true };
    throw Error("页面未显示可下载的图片");
  }
  const files = [];
  const types = { "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp" };
  for (const url of images.values()) {
    const filename = "image-" + files.length;
    const response = await page.fetch(url, { saveAs: input.stage + "/" + filename, timeout: 15000 });
    const type = types[(response.headers["content-type"] || "").split(";")[0].toLowerCase()];
    if (!response.ok || !type) throw Error("图片下载失败（HTTP " + response.status + "）");
    files.push({ filename, type });
  }
  return { author: post.author, date: post.date, caption: post.caption, files };
}

const entry = (await listTaskSpaces()).find(item => item.id === input.space);
if (!entry) throw Error("Instagram 任务窗口不可用");
let task;
if (entry.ownership === "user") {
  await fs.writeFile(leasePath, JSON.stringify({ id: entry.id, taskId: entry.taskId }), { mode: 0o600 });
  task = await claimTaskSpace(input.space);
} else if (entry.ownership === "agent") {
  const lease = JSON.parse(await fs.readFile(leasePath, "utf8").catch(() => "null"));
  if (lease?.id !== entry.id || lease.taskId !== entry.taskId) throw Error("Instagram 任务窗口正在使用");
  task = await useTaskSpace(input.space);
} else {
  throw Error("Instagram 任务窗口正在使用");
}
let page;
let result;
try {
  const tabs = await task.tabs();
  page = tabs.find(tab => tab.url?.startsWith("https://www.instagram.com/") && tab.label === input.tab)?.page;
  if (!page) throw Error("配置的窗口里没有 Instagram 标签");
  const url = await page.url();
  if (/\/(accounts\/login|challenge|checkpoint)(\/|$)/.test(new URL(url).pathname)) {
    throw Error("请在 Instagram 标签完成登录或验证");
  }
  const loggedIn = await page.evaluate(user => [...document.querySelectorAll('a[href]')].some(a =>
    new URL(a.href).pathname.toLowerCase() === "/" + user.toLowerCase() + "/" &&
    (a.querySelector("img,canvas") || a.textContent.trim().toLowerCase() === user.toLowerCase())), input.account);
  if (!loggedIn) {
    result = { blocked: true, error: "请打开 Instagram 首页并确认已登录指定账号" };
  } else if (input.profile) result = await readProfile(input.profile);
  else if (input.path) result = await readPost(input.path, input.cutoff);
  else result = { loggedIn };
} catch (error) {
  if (page && /\/(accounts\/login|challenge|checkpoint)(\/|$)/.test(new URL(await page.url()).pathname)) {
    result = { blocked: true, error: "请在 Instagram 标签完成登录或验证" };
  } else {
    result = { error: String(error.message || error).split("\n")[0].slice(0, 240) };
  }
} finally {
  await task.finish({ keep: (await task.tabs()).map(tab => tab.label) });
  await fs.unlink(leasePath);
}
await fs.writeFile(input.stage + "/result.json", JSON.stringify(result), { mode: 0o600 });
