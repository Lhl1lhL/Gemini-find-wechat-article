---
name: fetch-wechat-article
description: Fetch and read WeChat Official Account articles from mp.weixin.qq.com URLs, extracting title, account name, author, publish time, image count, links, and full article text. Use whenever the user shares a mp.weixin.qq.com link or asks to read, summarize, translate, extract, or fact-check a WeChat Official Account (微信公众号) article.
allowed-tools: execute_bash web_browser_agent
---
# fetch-wechat-article

Fetch and read public WeChat Official Account (`mp.weixin.qq.com`) articles cleanly, with automatic fallback to `web_browser_agent` when WeChat triggers its anti-bot verification page.

## When to Use

- The user shares a `mp.weixin.qq.com/s/...` link and asks to read, summarize, translate, extract, or fact-check it.
- Standard `google:browse` fails or cannot access a WeChat Official Account URL.

## Steps

1. Run the bundled script `scripts/fetch_wechat_article.py` first to try a fast direct fetch:

   ```bash
   python3 scripts/fetch_wechat_article.py "https://mp.weixin.qq.com/s/<article_id>"
   ```

2. Inspect the JSON `status` field:
   - `ok`: Use the extracted `title`, `account_name`, `author`, `publish_time`, `image_count`, `links`, and `content` directly.
   - `captcha_required`, `parse_incomplete`, `http_error`, or `network_error`: Fall back to `web_browser_agent:actuate` to open the exact user-provided URL and extract the title, official account name, author, publish time, and full body text.

3. Handle WeChat verification cleanly when using `web_browser_agent:actuate`:
   - If the page redirects to WeChat's verification prompt (for example, "当前环境异常，完成验证后即可继续访问。"), stop and ask the user to click "去验证" in the browser and complete human verification.
   - Also mention that they can paste the article text or screenshots if they prefer not to verify in the browser.
   - Once the user resumes, call `web_browser_agent:actuate` again on the active session to extract the full article content.

4. Present the article content clearly, and verify or fact-check any claims against primary sources when requested.

## Gotchas

- WeChat frequently blocks static fetchers and `google:browse` with anti-bot checks, so expect to fall back to `web_browser_agent` on many links.
- Never claim an article was read if the page is still stuck on a verification screen.
- Deleted, private, or region-restricted articles cannot be retrieved.
- Always include the required `Google-Agent` `User-Agent` header when making HTTP requests from `execute_bash` (handled automatically by `scripts/fetch_wechat_article.py`).
