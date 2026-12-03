# Demo recording credits

`openclaw-hermes-seo-demo.mp4` records the actual Slack SEO/AEO run in `#seo-aeo-research`, followed by its matching Arize Phoenix trace. Slack shows the request, OpenClaw's acknowledgment and handoff (`research-seo-1`), Hermes's search progress, and Hermes's cited findings with scope limits. Phoenix shows the corresponding Hermes trace tree, including `handoff.receive`, three `tool.web_search` spans, `tool.web_extract`, model calls, and `handoff.reply`.

Phoenix trace: `c420749a56d595226d2b336cf570e386` (root span `c1fa0cf643cbe25e`).

Captions are burned in at the bottom center in white with a black outline and no background box. The background music is mixed quietly under the screen recording. The `.srt` file is provided as a separate subtitle track.

Music: “Swimmey Texture” by Kevin MacLeod (incompetech.com), licensed under [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/).

Track page: https://incompetech.com/music/royalty-free/index.html?isrc=USUAN1100572

The standalone music file is not included.

The edit removes the idle Slack wait and a transient context menu; the request, agent handoff, Hermes findings, and Phoenix trace remain at normal playback speed.
