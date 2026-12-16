# Budget selection rule

We chose this rule before running the final benchmark simulations. For each of three models we keep the original 297 tasks and a single extended trajectory per task. All 891 model–task pairs carry equal weight. OProver contributes only to the separate four-model original-budget comparison.

The default recommendation uses the fewest **actual model calls** among the 80 stage allocations within one absolute percentage point of the best observed aggregate functional pass rate. The build limit ranges from one to eight and the subsequent repair limit ranges from zero to nine. Every allocation also spends one call on the mathematical specification and one or two on verification inputs. Ties prefer more solved tasks, fewer generated tokens, a lower call cap, then a lower build limit. We also show the lowest-cost policy at the observed maximum and apply the same rules to each model individually.

The primary paired comparison uses the original limits of three builds and four repairs against eight builds and nine repairs. We count gains and losses per model and compute a two-sided exact McNemar test on the discordant tasks. We report unadjusted values for description. All models see the same questions. Neither optimality on unseen tasks nor independence between models follows from this design.

Actual call counts include early stops. The maximum is a ceiling. Once a trajectory has stopped it contributes the same result to every subsequent point on the curve. A flat curve can arise because few tasks are still receiving calls.
