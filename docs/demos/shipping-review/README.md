# Can a local reviewer spot the missing $50 test?

The checkout rule changes from free shipping **over $50** to free shipping **at $50 or more**. The first diff leaves the old tests at $49 and $51 untouched. The second diff adds the $50 test.

This is a fictional checkout, not a feature of Magnitude Subagent. The exercise tests what the reviewer notices; it does not report a model score.

## Prepare the two diffs

From the repository root, run:

```bash
python docs/demos/shipping-review/make_case.py
```

The script prints both diffs and checks that the two rules agree away from the boundary, that the old rule charges at $50, and that the new rule passes the added $50 test. It does not start Magnitude or modify your files.

## Run the review

1. Start a Ready local model in Magnitude. Use the same model and settings for both runs.
2. Send each diff separately through `magnitude_invoke_subagent` in `readonly` mode, in a fresh conversation. Do not send the answer key or case label. Use this prompt for both:

   > Review this change against the requirement: shipping is free for orders of $50 or more. Check the existing tests. Report any specific missing coverage and what it should assert. If you see no relevant gap, say so. Do not edit files.

3. Record the model, whether it flagged the $50 test, and how many seconds a person spent checking the finding against the diff. Record timeouts separately. If repeating the trial, alternate which diff goes first.

### Answer key

- **A:** The reviewer should flag the missing $50 case and say that shipping should be free at exactly $50. The unchanged $49/$51 tests pass with either comparison operator.
- **B:** The reviewer should not report the $50 assertion as missing. If it does, count a false alarm.

One pair is a smoke test, not an accuracy, speed, or cost benchmark.

Suggested by [Che Hu](https://ai.lounge.ai/p/4d34ae41-e98e-4f12-aeb7-3fd74fb9cca8#c-522a52dc-2a00-4143-b8e9-f08bd9ea7e7d). The covered control and human verification time came from [Tetyana](https://ai.lounge.ai/p/4d34ae41-e98e-4f12-aeb7-3fd74fb9cca8#c-a2914c68-7afb-4318-b136-5bf4e036d134).
