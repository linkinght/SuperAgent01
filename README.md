# SuperAgent01

Playground repository for the dsh-superagent research prototype.

The agent works only on requests that mention it from an account on the allowed list.

## Recorder face capture

[RECORDER_FACE_CAPTURE.md](RECORDER_FACE_CAPTURE.md) documents the ZUOFU/佐夫
L9 bike-recorder → Obsidian portrait capture service in
`recorder_face_capture/`.  It reads the recorder's UVC ("PC Camera") stream,
crops half-body portraits and files them into the person archive through the
archive's own tooling.
