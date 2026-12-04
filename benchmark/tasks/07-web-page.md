# 7. Unit converter web page

Job `web-page` of `sandboxctl test`. The prompt the agent receives on a desktop image:

```text
Create an interactive web page in a single file, out/converter.html (HTML, CSS and JavaScript, no external libraries): a unit converter with three tabs (length, temperature, weight) that converts as you type, swaps the units with a button, looks good and works on a phone too.
Open it in Firefox on the desktop, really try it (type a few values and check the results, for instance 100 °C = 212 °F) and take a screenshot, out/screenshot.png; then close Firefox.
Reply with what you tried and the results.
```

On a headless image the desktop step is replaced by:

```text
There is no screen here: check the conversions by running the page's own JavaScript (for instance 100 °C = 212 °F) and make out/screenshot.png with `firefox --headless --screenshot`.
```

Passes when the agent answered and `out/` holds: `converter.html`, `screenshot.png`.

Source: [`jobs.py`](../../sandbox/src/sandboxctl/testing/jobs.py).
