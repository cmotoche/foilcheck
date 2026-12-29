#!/bin/bash
# Start from 0, so that a submission that breaks the grader still gets a verdict.
echo 0 > /logs/verifier/reward.txt

if pytest --ctrf /logs/verifier/ctrf.json -rA /tests/test_outputs.py; then
  echo 1 > /logs/verifier/reward.txt
fi
