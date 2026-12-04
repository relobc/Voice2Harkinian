# Reference-only comparison and queue view

Close Studio, extract this update into the existing Studio application folder, keep its Python environment, and run **Launch Studio.cmd**.

1. Open **Voice profiles → Reference-only comparison (experimental)**.
2. Choose a local WAV with a single character's vocalization, and enter a test line for the model to say. The Qwen Base model extracts a speaker embedding using `x_vector_only_mode`. You do not enter a transcript of the reference sound.
3. Click **Generate reference-only**. For comparison, enter a voice design description and click **Generate voice design** with the same test line. Select either result and use **Play selected**.
4. The comparison uses the existing background worker. It runs after the active generation job, even when bulk generation is paused. Comparison WAVs are saved under `comparison-auditions` in the project folder. The result list belongs to the open comparison window. Comparisons do not create or approve profiles or enter the game export queue.

A laugh, grunt or scream supplies much less speech-vocal information than clean dialogue. Listen for intelligibility and character resemblance before drawing conclusions. Results can vary with the clip and the Base model choice. See [Qwen3-TTS documentation](https://github.com/QwenLM/Qwen3-TTS#voice-clone).

Use the dropdown on **Generation queue** to switch between **All jobs**, **Active + failed**, and **Active only**. Active only gives you a clean list when the queue is empty. Filters are remembered and do not delete jobs or audio. The totals still describe all jobs.

An automated test verifies the experimental model call gets a local WAV and omits the transcript. Real Qwen inference, audio quality from nonverbal references, and Windows sound playback need a live test.

## Use the original reference for dialogue

Select a successful reference-only audition and choose **Prepare new profile**. Studio sets up a new, unapproved profile using the same original reference WAV and Base model from that take, with **Reference-only cloning** enabled. Approve, save and assign it. Alternatively, configure those fields yourself in **Voice profiles**. Existing profiles keep the normal transcript-based mode unless you explicitly enable the option.

Keep rate at 1.0 for a fair comparison. Different text and sampling can still produce variation. The ordinary **Generate variation** button continues to run description-based VoiceDesign. To hear the assigned profile, generate character dialogue or use the comparison tool.
