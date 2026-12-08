# The web app

[Back to the README](../README.md)

What each part of the interface does, and the frontend's design decisions.

The layout follows chat assistants: a **History** panel on the left lists
every chat, and the selected chat fills the rest. One chat is one PDF.

| Part | What it does |
|---|---|
| Login | Log in or create an account. Server errors (wrong password, email taken, rate limit) are shown as they come back. |
| New chat | Pick a PDF or drop it on the page. Wrong file types and files over 20 MB are rejected right away, and the server checks again. |
| History (left) | Every chat, newest first, named after what its PDF is about (the summary's title; the filename until the summary exists). Chats still processing or that failed say so. The list refreshes every 2 s while anything is processing. Each chat has a delete button (shown on hover or focus, always on touch screens) that asks for confirmation first; a chat can't be deleted while its PDF is still being processed. On small screens the panel slides in from a menu button. |
| Summary (first reply) | The uploaded PDF appears as your first message, and the summary is the first reply: title, overview, the topics it covers with page numbers, what you'll learn, key terms and, if turned on, charts. It's written once with your current settings, saved, and loaded instantly after that. If your settings have changed since, the summary offers **Regenerate with current settings**. The question box opens once the summary is shown; if the summary fails, the error is shown with **Try again** and questions open anyway. |
| Chat | Questions on the right, answers on the left, newest at the bottom. Reopening a chat (even after logging out, or on another device) reloads its questions and answers from the server. |
| Model (chat header) | Which model answers: **Default (Anthropic)**, where the brackets name your default model (or, if it's unavailable, the one actually used, e.g. "Default (Ollama GPU, Anthropic unavailable)"), or one model exactly. The models are grouped under **Cloud LLM** (Anthropic) and **Local LLM** (gpt-oss, Ollama GPU, Ollama). Unavailable models are disabled, with the reason as a tooltip. |
| Answers | Citations such as `[p. 2]` are buttons: clicking one expands the source snippets for that page. Every source can be expanded. Under the answer: who answered (for example "by Ollama") and how long it took. Refusals are labelled "Not found in the document". |
| Settings (bottom left) | **Summaries:** tone (Professional, Simple, Friendly, Academic), length (Brief, Standard, Detailed) and **Include charts**. **Answers:** the **default model** (Anthropic by default), which Default tries first before falling back to the others. **Appearance:** theme (Light by default, Dark, or System to follow the OS) and text size. Also Log out. Remembered in this browser (`localStorage`). |
| Charts | Drawn from numeric data the summary found in the PDF, such as a results table: a bar chart to compare categories or a line chart for values over time, with the pages they come from. Hovering shows each value; **Show data** gives the numbers as a table (also what screen readers use). |

Frontend design decisions ([frontend/src/](../frontend/src/)):

- **No token in JavaScript.** The session is an HttpOnly cookie, so
  `document.cookie` can't see it. [api.ts](../frontend/src/api.ts) sends the CSRF
  header on every request.
- **Answers are text, never HTML.** React escapes everything it renders, and
  an ESLint rule bans `dangerouslySetInnerHTML` project-wide, because answers
  come from an LLM that read untrusted PDFs. A test feeds in an
  `<img onerror=...>` answer and checks that no element is created.
- **Strict CSP from Nginx.** The policy is
  `default-src 'self'; script-src 'self'`, with no inline scripts or styles,
  so even injected markup couldn't run scripts.
- **Expired sessions.** A 401 from any request sends the user back to the
  login page.
- **No extra libraries.** There's no router, state library, UI kit, icon set
  or chart library: the icons are a few inline SVG paths and the charts are
  hand-drawn SVG ([SummaryChart.tsx](../frontend/src/components/SummaryChart.tsx)),
  so the whole bundle is 78 kB gzipped.
- **Settings are allowlists at both ends.** [settings.ts](../frontend/src/settings.ts)
  replaces any stored value it doesn't recognise with the default, and the
  backend rejects anything outside its own list with a 400, so a hand-edited
  `localStorage` can't smuggle text into a prompt.
- **Light by default.** Colours are CSS variables; the theme setting puts
  `data-theme` on `<html>`, and dark mode has its own palette rather than an
  automatic inversion.
