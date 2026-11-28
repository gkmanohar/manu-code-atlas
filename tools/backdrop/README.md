# Backdrop images

`static/img/bg-dark.jpg` and `static/img/bg-light.jpg` are rendered locally from `room.html`
(a small three.js living-room scene, evening and daylight). No photographs or third-party images are used.

1. Copy `static/vendor/three/three.module.js` and `three.core.js` next to `room.html`.
2. `python render.py` renders `raw_dark.png` and `raw_light.png` with headless Chromium (Playwright).
3. `python post.py` adds depth-of-field blur, bloom, vignette and grain and writes the two JPEGs.
   The shipped light image was then desaturated and given a cool lavender-grey veil; the dark one was brightened by 1.28.
