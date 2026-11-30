# App metrics (2026-11-30T14:31:36+00:00)

Apps: 74  core_hash: d524198882bcd921  catalog: 745 tok (head 24) / 202 ids-only / 6288 all-full

| app | ifT | par | out | cfg | state | caps | refs | pri | flags |
|---|---:|---:|---:|---:|---|---|---:|---|---|
| `diagnose` | 48 | 14 | 25 | 4 | tab+g | y | 8 | medium | module_state, state_echo, many_params, many_outputs, merge_survivor |
| `code_scan` | 54 | 14 | 14 | 4 | tab | y | 6 | medium | undeclared_config, many_params, merge_survivor |
| `call_site_audit` | 43 | 14 | 13 | 3 | tab | y | 8 | medium | undeclared_config, state_echo, many_params |
| `claim_audit` | 37 | 12 | 14 | 3 | tab | y | 7 | medium | undeclared_config, state_echo, merge_survivor |
| `relevance_score` | 79 | 9 | 11 | 3 | tab | y | 4 | low | undeclared_config, state_echo |
| `source_diversity` | 79 | 8 | 16 | 4 | tab | y | 5 | low | undeclared_config, state_echo |
| `field_extract` | 73 | 11 | 13 | 4 | tab | y | 5 | low | undeclared_config, state_echo |
| `change_brief` | 68 | 13 | 27 | 4 | tab | y | 5 | low | state_echo, many_params, many_outputs |
| `context_audit` | 60 | 11 | 15 | 3 | tab | y | 5 | low | undeclared_config, state_echo |
| `source_dedup` | 59 | 12 | 16 | 4 | tab | y | 5 | low | undeclared_config, state_echo |
| `test_scaffold` | 56 | 10 | 11 | 3 | tab | y | 7 | low | undeclared_config, state_echo |
| `run_diagnose` | 49 | 14 | 20 | 2 | tab | y | 5 | low | state_echo, many_params, merge_survivor |
| `run_compose` | 48 | 13 | 18 | 3 | tab | y | 5 | low | state_echo, many_params, merge_survivor |
| `data_profile` | 46 | 11 | 17 | 4 | tab | y | 3 | low | undeclared_config, state_echo |
| `api_diff` | 43 | 12 | 16 | 4 | tab | y | 8 | low | undeclared_config, state_echo |
| `image_describe` | 41 | 6 | 12 | 1 | tab+g | y | 5 | low | module_state |
| `repo_map` | 39 | 8 | 20 | 3 | tab | y | 7 | low | undeclared_config, state_echo |
| `run_control` | 39 | 13 | 20 | 2 | tab | y | 6 | low | state_echo, many_params, merge_survivor |
| `change_impact` | 38 | 12 | 16 | 4 | tab | y | 8 | low | undeclared_config, state_echo |
| `pdf_reader` | 38 | 7 | 10 | 1 | tab+g | y | 8 | low | module_state |
| `evidence_synth` | 37 | 13 | 13 | 3 | tab | y | 6 | low | state_echo, many_params, merge_survivor |
| `recipe_book` | 37 | 9 | 10 | 2 | tab | y | 6 | low | undeclared_config, state_echo |
| `data_join` | 36 | 12 | 11 | 2 | tab | y | 5 | low | undeclared_config, state_echo |
| `terminal` | 118 | 2 | 8 | 8 | tab | y | 8 | low | undeclared_config |
| `research_loop` | 75 | 12 | 15 | 3 | tab | y | 5 | low | state_echo, merge_survivor |
| `answer` | 68 | 11 | 11 | 4 | tab | y | 11 | low | state_echo, merge_survivor |
| `launch_decision` | 63 | 12 | 20 | 2 | tab | y | 4 | low | state_echo, merge_survivor |
| `query_reformer` | 58 | 14 | 11 | 3 | tab | y | 6 | low | state_echo, many_params |
| `code_gate` | 57 | 14 | 15 | 5 | tab | y | 5 | low | many_params, merge_survivor |
| `plan_rehearsal` | 57 | 12 | 19 | 3 | tab | y | 5 | low | state_echo, merge_survivor |
| `plan_validate` | 57 | 13 | 26 | 6 | tab | y | 6 | low | many_params, many_outputs |
| `source_compare` | 56 | 14 | 12 | 5 | tab | y | 4 | low | state_echo, many_params |
| `regression_proof` | 50 | 13 | 13 | 6 | tab | y | 5 | low | state_echo, many_params |
| `toolchain_probe` | 44 | 8 | 14 | 3 | tab | y | 5 | low | undeclared_config |
| `handoff_card` | 38 | 13 | 10 | 2 | tab | y | 4 | low | state_echo, many_params |
| `test_coverage_map` | 38 | 8 | 14 | 5 | tab | y | 9 | low | undeclared_config |
| `commit_message` | 35 | 9 | 11 | 3 | tab | y | 5 | low | undeclared_config |
| `agent_chat` | 33 | 6 | 10 | 4 | tab | y | 8 | low | undeclared_config |
| `feed_reader` | 32 | 5 | 7 | 1 | tab | y | 10 | low | overlap |
| `flaky_detector` | 31 | 8 | 18 | 4 | tab | y | 7 | low | undeclared_config |
| `fetch_url` | 30 | 5 | 9 | 1 | tab | y | 13 | low | overlap |
| `test_selector` | 28 | 8 | 10 | 4 | tab | y | 7 | low | undeclared_config |
| `provenance_check` | 86 | 12 | 15 | 4 | tab | y | 5 | low | state_echo |
| `generality_audit` | 72 | 8 | 13 | 3 | tab | y | 6 | low | state_echo |
| `temporal_audit` | 62 | 9 | 14 | 3 | tab | y | 6 | low | state_echo |
| `source_appraisal` | 60 | 12 | 15 | 4 | tab | y | 6 | low | state_echo |
| `search_pool` | 59 | 8 | 9 | 3 | tab | y | 5 | low | state_echo |
| `edit_plan` | 49 | 11 | 13 | 3 | tab | y | 8 | low | state_echo |
| `sqlite_query` | 64 | 6 | 5 | 2 | tab | - | 5 | low |  |
| `cron_job` | 54 | 6 | 10 | 3 | tab | - | 7 | low |  |
| `source_rank` | 50 | 5 | 8 | 3 | tab | y | 5 | low |  |
| `reminder` | 46 | 5 | 14 | 3 | tab | - | 6 | low |  |
| `stage_digest` | 44 | 7 | 11 | 3 | tab | y | 5 | low |  |
| `workflow` | 41 | 11 | 9 | 1 | tab | y | 5 | low |  |
| `patch_sketch` | 39 | 12 | 16 | 3 | tab | y | 6 | low |  |
| `code_outline` | 38 | 7 | 9 | 3 | tab | y | 10 | low |  |
| `http_api` | 37 | 8 | 11 | 4 | tab | y | 13 | low |  |
| `read_from_file` | 37 | 3 | 9 | 1 | tab | - | 29 | low |  |
| `csv_table` | 36 | 10 | 10 | 1 | tab | y | 9 | low |  |
| `agent_mail` | 35 | 8 | 11 | 3 | tab | y | 7 | low |  |
| `write_to_file` | 34 | 2 | 2 | 2 | tab | - | 13 | low |  |
| `notify` | 33 | 3 | 12 | 7 | tab | y | 16 | low |  |
| `python_sandbox` | 33 | 5 | 8 | 3 | tab | y | 11 | low |  |
| `edit_file` | 32 | 4 | 2 | 2 | tab | - | 11 | low |  |
| `patch_apply` | 32 | 8 | 10 | 2 | tab | - | 7 | low |  |
| `git` | 31 | 7 | 8 | 2 | tab | y | 12 | low |  |
| `memory_search` | 29 | 4 | 9 | 3 | tab | - | 7 | low |  |
| `file_search` | 28 | 4 | 3 | 1 | tab | - | 19 | low |  |
| `file_watch` | 28 | 4 | 3 | 2 | tab | y | 5 | low |  |
| `list_directory` | 28 | 3 | 1 | 1 | tab | - | 95 | low |  |
| `text_diff` | 26 | 8 | 8 | 2 | tab | y | 10 | low |  |
| `web_search` | 26 | 3 | 5 | 2 | tab | y | 18 | low |  |
| `code_grep` | 25 | 8 | 6 | 3 | tab | y | 13 | low |  |
| `html_to_text` | 25 | 5 | 8 | 3 | tab | y | 8 | low |  |
