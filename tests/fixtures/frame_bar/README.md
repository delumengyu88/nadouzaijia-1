Fixtures for tests/test_frame_bar.py.

- `bar_1200.jpg`, `bar_960.jpg`, `bar_960_small.jpg`: top strips of real frames from the capture
  tool, at three different window scales (1200 px wide as captured, and two frames shrunk to
  960 px). Below the title bar the picture is heavily blurred, so no program content is readable.
  The bars show only the operator name and device id.
- Everything else the tests need (no-bar pictures, look-alike icon rows) is drawn in the test.
- `../../src/nadou/assets/capture_bar_buttons.png` (the template) holds only the six window
  buttons, no text.
