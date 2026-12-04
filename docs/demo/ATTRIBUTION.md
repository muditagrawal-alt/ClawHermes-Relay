# Demo video credits and edit notes

`openclaw-hermes-slack-phoenix-demo.mp4` is a refreshed edit of the verified screen recording in `openclaw-hermes-seo-demo.mp4`. It opens with the supplied title-card/thumbnail, dissolves into the Slack workflow, and ends in the matching Arize Phoenix trace. The source recording shows the teammate request, OpenClaw handoff (`research-seo-1`), Hermes's cited findings and scope limits, and the corresponding Phoenix trace tree, including `handoff.receive`, three `tool.web_search` spans, `tool.web_extract`, model calls, and `handoff.reply`. The source recording ends before OpenClaw's final synthesis; the full Slack E2E suite verifies that reply separately.

Phoenix trace: `c420749a56d595226d2b336cf570e386` (root span `c1fa0cf643cbe25e`).

The screen footage is cropped to a 16:9 app view: the Slack segment drops the desktop strip, and the Phoenix segment focuses on the trace panel without the browser frame. Captions are burned in at the bottom center in white with a dark outline and no background box. The matching `.srt` is supplied separately. The original recording's idle Slack wait and transient context menu are cut; active workflow footage stays at normal speed.

Music: “Swimmey Texture” by Kevin MacLeod (incompetech.com), licensed under [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/).

Track page: <https://incompetech.com/music/royalty-free/index.html?isrc=USUAN1100572>

The source MP3 is included as [`assets-swimmey-texture.mp3`](assets-swimmey-texture.mp3) for attribution and reproducibility. The title-card artwork is provided as [`openclaw-hermes-demo-thumbnail.png`](openclaw-hermes-demo-thumbnail.png) and is also used at the start of the video.
