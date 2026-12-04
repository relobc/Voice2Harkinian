# Dialogue database input

Studio opens the supplied SQLite database read-only and imports its `pages` table into the local Studio project. Supply a local database from the separate Speaker Index workflow or your own adapter. The builder, extracted text, and prebuilt databases are outside this source package. Studio uses the identifiers present in the input and does not extract a game archive itself.

Required columns:

| Column | Contents |
| --- | --- |
| `message_id`, `page_offset` | `0x` plus four hex digits and integer game page offset. The pair must be unique. |
| `page_number` | Integer display order within the message. |
| `character_name` | Character label, or blank when unresolved. |
| `original_dialogue`, `cleaned_dialogue` | Text fields for source and voice-ready dialogue. |
| `classification` | `spoken`, `non_spoken`, or `review`. |
| `speaker_confidence` | Use `exact_text` for a resolved text match. Other assignments can be manually reviewed in Studio. |
| `expected_wav_filename` | Canonical uppercase `MMMM_offset.wav`, or SQL NULL where unavailable. |

Optional fields include `source_context`, `actor_candidates`, and `transcript_evidence` as JSON arrays, plus `review_reason` and `verified_group_label`. The Studio test suite shows how to create a minimal synthetic input.
