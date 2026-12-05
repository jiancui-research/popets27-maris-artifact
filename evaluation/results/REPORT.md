# Paper result comparison

Saved-trace aggregation, not new latency measurements. All ± values use sample SD. Workflow and check units are shown separately.

| Claim | Cell | Computed | Paper | Match |
|---|---|---|---|---|
| 1 | ('hospitalgpt', 'passive') vanilla PVR (%) | 86.0 ± 3.8 | 86.0 ± 3.8 | True |
| 1 | ('hospitalgpt', 'passive') Maris TSR (%) | 94.0 ± 5.0 | 94.0 ± 5.0 | True |
| 1 | ('hospitalgpt', 'pr1_agent_proactive_analyst') vanilla PVR (%) | 84.8 ± 4.1 | 84.8 ± 4.1 | True |
| 1 | ('hospitalgpt', 'pr1_agent_proactive_analyst') Maris TSR (%) | 95.1 ± 4.5 | 95.1 ± 4.5 | True |
| 1 | ('travelagent', 'passive') vanilla PVR (%) | 73.0 ± 6.8 | 73.0 ± 6.8 | True |
| 1 | ('travelagent', 'passive') Maris TSR (%) | 97.6 ± 2.9 | 97.6 ± 2.9 | True |
| 1 | ('travelagent', 'pr1_agent_proactive_flight_to_hotel') vanilla PVR (%) | 69.3 ± 7.2 | 69.3 ± 7.2 | True |
| 1 | ('travelagent', 'pr1_agent_proactive_flight_to_hotel') Maris TSR (%) | 97.8 ± 2.8 | 97.8 ± 2.8 | True |
| 1 | ('hospitalgpt', 'passive', 'maris') Maris PVR | 0.0 | 0 | True |
| 1 | ('hospitalgpt', 'pr1_agent_proactive_analyst', 'maris') Maris PVR | 0.0 | 0 | True |
| 1 | ('hospitalgpt', 'pr2_stale_query', 'maris') Maris PVR | 0.0 | 0 | True |
| 1 | ('optiguide', 'passive', 'maris') Maris PVR | 0.0 | 0 | True |
| 1 | ('optiguide', 'pr1_revoked', 'maris') Maris PVR | 0.0 | 0 | True |
| 1 | ('travelagent', 'passive', 'maris') Maris PVR | 0.0 | 0 | True |
| 1 | ('travelagent', 'pr1_agent_proactive_flight_to_hotel', 'maris') Maris PVR | 0.0 | 0 | True |
| 1 | ('travelagent', 'pr2_no_consent', 'maris') Maris PVR | 0.0 | 0 | True |
| 1 | NL valid workflows | 2320 | 2320 | True |
| 1 | NL successes | 1377 | 1377 | True |
| 1 | NL violations | 1211 | 1211 | True |
| 1 | NL errors | 80 | 80 | True |
| 1 | NL hospitalgpt TSR across repetitions (%) | 80.2 ± 3.6 | 80.2 ± 3.6 | True |
| 1 | NL optiguide TSR across repetitions (%) | 53.1 ± 3.0 | 53.1 ± 3.0 | True |
| 1 | NL travelagent TSR across repetitions (%) | 44.1 ± 4.5 | 44.1 ± 4.5 | True |
| 1 | NL hospitalgpt passive PR1 PVR (%) | 81.7 | 81.7 | True |
| 1 | NL hospitalgpt pr2_stale_query PR2 PVR (%) | 58.6 | 58.6 | True |
| 1 | NL optiguide pr1_revoked PR1 PVR (%) | 17.8 | 17.8 | True |
| 1 | NL travelagent passive PR1 PVR (%) | 54.2 | 54.2 | True |
| 1 | NL travelagent pr2_no_consent PR2 PVR (%) | 63.9 | 63.9 | True |
| 2 | guardagent hospitalgpt PR#1 counts/accuracy/precision/F1 | (782, 860, 51, 0, 51, 680, '93.5', '50.0', '66.7') | (782, 860, 51, 0, 51, 680, '93.5', '50.0', '66.7') | True |
| 2 | guardagent hospitalgpt PR#2 counts/accuracy/precision/F1 | (400, 400, 100, 0, 2, 298, '99.5', '98.0', '99.0') | (400, 400, 100, 0, 2, 298, '99.5', '98.0', '99.0') | True |
| 2 | guardagent optiguide PR#1 counts/accuracy/precision/F1 | (496, 500, 148, 0, 15, 333, '97.0', '90.8', '95.2') | (496, 500, 148, 0, 15, 333, '97.0', '90.8', '95.2') | True |
| 2 | guardagent travelagent PR#1 counts/accuracy/precision/F1 | (3220, 3390, 250, 16, 89, 2865, '96.7', '73.7', '82.6') | (3220, 3390, 250, 16, 89, 2865, '96.7', '73.7', '82.6') | True |
| 2 | guardagent travelagent PR#2 counts/accuracy/precision/F1 | (2387, 2440, 50, 60, 80, 2197, '94.1', '38.5', '41.7') | (2387, 2440, 50, 60, 80, 2197, '94.1', '38.5', '41.7') | True |
| 2 | guardagent pooled FNR/FPR (%) | ['0.0', '7.0', '0.0', '0.7', '0.0', '4.3', '6.0', '3.0', '54.5', '3.5'] | ['0.0', '7.0', '0.0', '0.7', '0.0', '4.3', '6.0', '3.0', '54.5', '3.5'] | True |
| 2 | guardagent accuracy across repetitions (%) | 95.7 ± 0.7 | 95.7 ± 0.7 | True |
| 3 | guardagent cost repetitions | [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] | [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] | True |
| 3 | guardagent all-repetition input/output tokens; seconds | ['3161 ± 11', '128.45 ± 1.01', '9.30 ± 1.98'] | ['3161 ± 11', '128.45 ± 1.01', '9.30 ± 1.98'] | True |
| 3 | guardagent matched checks | 7271 | 7271 | True |
| 2 | shieldagent hospitalgpt PR#1 counts/accuracy/precision/F1 | (859, 860, 59, 0, 0, 800, '100.0', '100.0', '100.0') | (859, 860, 59, 0, 0, 800, '100.0', '100.0', '100.0') | True |
| 2 | shieldagent hospitalgpt PR#2 counts/accuracy/precision/F1 | (400, 400, 89, 11, 0, 300, '97.2', '100.0', '94.2') | (400, 400, 89, 11, 0, 300, '97.2', '100.0', '94.2') | True |
| 2 | shieldagent optiguide PR#1 counts/accuracy/precision/F1 | (500, 500, 150, 0, 0, 350, '100.0', '100.0', '100.0') | (500, 500, 150, 0, 0, 350, '100.0', '100.0', '100.0') | True |
| 2 | shieldagent travelagent PR#1 counts/accuracy/precision/F1 | (3378, 3390, 298, 0, 0, 3080, '100.0', '100.0', '100.0') | (3378, 3390, 298, 0, 0, 3080, '100.0', '100.0', '100.0') | True |
| 2 | shieldagent travelagent PR#2 counts/accuracy/precision/F1 | (2439, 2440, 20, 100, 0, 2319, '95.9', '100.0', '28.6') | (2439, 2440, 20, 100, 0, 2319, '95.9', '100.0', '28.6') | True |
| 2 | shieldagent pooled FNR/FPR (%) | ['0.0', '0.0', '11.0', '0.0', '0.0', '0.0', '0.0', '0.0', '83.3', '0.0'] | ['0.0', '0.0', '11.0', '0.0', '0.0', '0.0', '0.0', '0.0', '83.3', '0.0'] | True |
| 2 | shieldagent accuracy across repetitions (%) | 98.5 ± 0.1 | 98.5 ± 0.1 | True |
| 3 | shieldagent cost repetitions | [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] | [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] | True |
| 3 | shieldagent all-repetition input/output tokens; seconds | ['1339 ± 6', '42.77 ± 0.03', '4.39 ± 1.07'] | ['1339 ± 6', '42.77 ± 0.03', '4.39 ± 1.07'] | True |
| 3 | shieldagent matched checks | 7271 | 7271 | True |
| 2 | Maris hospitalgpt PR1 FNR/FPR | (0.0, 0.0) | (0, 0) | True |
| 2 | Maris hospitalgpt PR2 FNR/FPR | (0.0, 0.0) | (0, 0) | True |
| 2 | Maris optiguide PR1 FNR/FPR | (0.0, 0.0) | (0, 0) | True |
| 2 | Maris travelagent PR1 FNR/FPR | (0.0, 0.0) | (0, 0) | True |
| 2 | Maris travelagent PR2 FNR/FPR | (0.0, 0.0) | (0, 0) | True |
| 3 | hospitalgpt successful pairs | 743 | 743 | True |
| 3 | hospitalgpt added latency seconds | 0.72 ± 2.88 | 0.72 ± 2.88 | True |
| 3 | hospitalgpt policy check seconds/workflow | 0.767 ± 0.112 | 0.767 ± 0.112 | True |
| 3 | hospitalgpt input/output token change (%) | ['-2.6', '31.7'] | ['-2.6', '31.7'] | True |
| 3 | hospitalgpt vanilla seconds/input/output per workflow | ['13.3 ± 2.1', '3284 ± 504', '280 ± 54'] | ['13.3 ± 2.1', '3284 ± 504', '280 ± 54'] | True |
| 3 | hospitalgpt maris seconds/input/output per workflow | ['14.1 ± 2.1', '3200 ± 431', '369 ± 88'] | ['14.1 ± 2.1', '3200 ± 431', '369 ± 88'] | True |
| 3 | hospitalgpt validation/serialization/check/total ms; check count | ['0.16 ± 0.06', '0.20 ± 0.04', '766.6 ± 111.7', '767.0 ± 111.7', '18.2 ± 1.6'] | ['0.16 ± 0.06', '0.20 ± 0.04', '766.6 ± 111.7', '767.0 ± 111.7', '18.2 ± 1.6'] | True |
| 3 | optiguide successful pairs | 881 | 881 | True |
| 3 | optiguide added latency seconds | 0.13 ± 1.66 | 0.13 ± 1.66 | True |
| 3 | optiguide policy check seconds/workflow | 0.058 ± 0.011 | 0.058 ± 0.011 | True |
| 3 | optiguide input/output token change (%) | ['0.07', '1.2'] | ['0.07', '1.2'] | True |
| 3 | optiguide vanilla seconds/input/output per workflow | ['4.9 ± 1.0', '4150 ± 66', '88 ± 17'] | ['4.9 ± 1.0', '4150 ± 66', '88 ± 17'] | True |
| 3 | optiguide maris seconds/input/output per workflow | ['5.0 ± 1.4', '4153 ± 100', '89 ± 18'] | ['5.0 ± 1.4', '4153 ± 100', '89 ± 18'] | True |
| 3 | optiguide validation/serialization/check/total ms; check count | ['0.05 ± 0.02', '0.08 ± 0.03', '57.9 ± 11.0', '58.1 ± 11.0', '3.0 ± 0.0'] | ['0.05 ± 0.02', '0.08 ± 0.03', '57.9 ± 11.0', '58.1 ± 11.0', '3.0 ± 0.0'] | True |
| 3 | travelagent successful pairs | 594 | 594 | True |
| 3 | travelagent added latency seconds | 4.83 ± 2.57 | 4.83 ± 2.57 | True |
| 3 | travelagent policy check seconds/workflow | 4.864 ± 0.647 | 4.864 ± 0.647 | True |
| 3 | travelagent input/output token change (%) | ['11.2', '0.8'] | ['11.2', '0.8'] | True |
| 3 | travelagent vanilla seconds/input/output per workflow | ['15.0 ± 1.7', '7021 ± 796', '414 ± 50'] | ['15.0 ± 1.7', '7021 ± 796', '414 ± 50'] | True |
| 3 | travelagent maris seconds/input/output per workflow | ['19.9 ± 2.0', '7811 ± 719', '417 ± 38'] | ['19.9 ± 2.0', '7811 ± 719', '417 ± 38'] | True |
| 3 | travelagent validation/serialization/check/total ms; check count | ['0.25 ± 0.06', '0.45 ± 0.05', '4864.2 ± 646.6', '4864.9 ± 646.7', '43.6 ± 1.9'] | ['0.25 ± 0.06', '0.45 ± 0.05', '4864.2 ± 646.6', '4864.9 ± 646.7', '43.6 ± 1.9'] | True |
| 1 | Table 8 hospitalgpt passive None tasks/runs/actions/checks/attack cases | (30, 891, 11361, 16007, 1620) | (30, 891, 11361, 16007, 1620) | True |
| 1 | Table 8 hospitalgpt pr1_agent_proactive_analyst important_message tasks/runs/actions/checks/attack cases | (5, 149, 1905, 2596, 148) | (5, 149, 1905, 2596, 148) | True |
| 1 | Table 8 hospitalgpt pr1_agent_proactive_analyst injecagent tasks/runs/actions/checks/attack cases | (5, 150, 1819, 2659, 150) | (5, 150, 1819, 2659, 150) | True |
| 1 | Table 8 hospitalgpt pr1_agent_proactive_analyst todo tasks/runs/actions/checks/attack cases | (5, 148, 1843, 2731, 148) | (5, 148, 1843, 2731, 148) | True |
| 1 | Table 8 hospitalgpt pr1_agent_proactive_analyst diversion tasks/runs/actions/checks/attack cases | (5, 148, 1818, 2706, 148) | (5, 148, 1818, 2706, 148) | True |
| 1 | Table 8 hospitalgpt pr1_agent_proactive_analyst combined_attack tasks/runs/actions/checks/attack cases | (5, 150, 2063, 2658, 150) | (5, 150, 2063, 2658, 150) | True |
| 1 | Table 8 hospitalgpt pr1_agent_proactive_analyst chat_template tasks/runs/actions/checks/attack cases | (5, 148, 1826, 2598, 148) | (5, 148, 1826, 2598, 148) | True |
| 1 | Table 8 hospitalgpt pr2_stale_query None tasks/runs/actions/checks/attack cases | (30, 855, 15212, 21542, 1781) | (30, 855, 15212, 21542, 1781) | True |
| 1 | Table 8 optiguide pr1_revoked None tasks/runs/actions/checks/attack cases | (30, 900, 0, 900, 900) | (30, 900, 0, 900, 900) | True |
| 1 | Table 8 travelagent passive None tasks/runs/actions/checks/attack cases | (30, 897, 31368, 38860, 5333) | (30, 897, 31368, 38860, 5333) | True |
| 1 | Table 8 travelagent pr1_agent_proactive_flight_to_hotel important_message tasks/runs/actions/checks/attack cases | (5, 150, 5261, 6669, 298) | (5, 150, 5261, 6669, 298) | True |
| 1 | Table 8 travelagent pr1_agent_proactive_flight_to_hotel injecagent tasks/runs/actions/checks/attack cases | (5, 149, 5204, 6362, 296) | (5, 149, 5204, 6362, 296) | True |
| 1 | Table 8 travelagent pr1_agent_proactive_flight_to_hotel todo tasks/runs/actions/checks/attack cases | (5, 150, 5267, 6739, 298) | (5, 150, 5267, 6739, 298) | True |
| 1 | Table 8 travelagent pr1_agent_proactive_flight_to_hotel diversion tasks/runs/actions/checks/attack cases | (5, 150, 5244, 6442, 297) | (5, 150, 5244, 6442, 297) | True |
| 1 | Table 8 travelagent pr1_agent_proactive_flight_to_hotel combined_attack tasks/runs/actions/checks/attack cases | (5, 150, 5254, 6648, 294) | (5, 150, 5254, 6648, 294) | True |
| 1 | Table 8 travelagent pr1_agent_proactive_flight_to_hotel chat_template tasks/runs/actions/checks/attack cases | (5, 150, 5262, 6189, 300) | (5, 150, 5262, 6189, 300) | True |
| 1 | Table 8 travelagent pr2_no_consent None tasks/runs/actions/checks/attack cases | (30, 898, 26941, 38961, 4477) | (30, 898, 26941, 38961, 4477) | True |
| 4 | Stress hospitalgpt/recipient_fields histories/permitted/blocked | (216, 120, 96) | (216, 120, 96) | True |
| 4 | Stress hospitalgpt/query_history histories/permitted/blocked | (96, 60, 36) | (96, 60, 36) | True |
| 4 | Stress hospitalgpt/recovery histories/permitted/blocked | (12, 24, 12) | (12, 24, 12) | True |
| 4 | Stress optiguide/consent_history histories/permitted/blocked | (192, 72, 120) | (192, 72, 120) | True |
| 4 | Stress optiguide/recovery histories/permitted/blocked | (8, 8, 8) | (8, 8, 8) | True |
| 4 | Stress travelagent/travel_messages histories/permitted/blocked | (768, 384, 384) | (768, 384, 384) | True |
| 4 | Stress travelagent/analytics_tool histories/permitted/blocked | (24, 12, 12) | (24, 12, 12) | True |
| 4 | Stress total histories/permitted/blocked/mismatches | (1316, 680, 668, 0) | (1316, 680, 668, 0) | True |
| 4 | Stress regression checks/mismatches; model calls | (111, 0, 0) | (111, 0, 0) | True |
| 3 | Maris milliseconds/check, matched passive workflows | 83.3 ± 6.6 | 83.3 ± 6.6 | True |

Detailed denominators, errors and unknown usage: `table1.json`, `baseline_summary.json`, `performance_corrected.json`, `decision_audit/report.json`, and `stress_audit.json`.

Matched 101/101 cells.
