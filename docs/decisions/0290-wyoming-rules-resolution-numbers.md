# 0290 Wyoming rules resolutions keep their public numbers

## Context

Wyoming's 2027 change list (`api.wyoleg.gov`) numbers the House rules resolutions HR 1 and HR 2 and the joint rules JR 1. The bill endpoint files them under `billType` 'HJ' and 'SJ'. The parser (decision 0149) stops on any `billType` that differs from the number's prefix, so every 2027 run since 2026-11-25 failed on HR 1 and wrote nothing for the session.

## Decision

The number on the list is the bill's public identifier and its key (rule 6). HR maps to API type 'HJ', origin House, kind resolution. JR maps to API type 'SJ', no single origin chamber (joint rules are adopted by both houses), kind joint resolution. Any other mismatch between the number and `billType` still stops the parser.

## Consequence

Wyoming's 2027 session loads, with HR 1, HR 2 and JR 1 under those identifiers. A new rules prefix the API adds later stops the run again, by design, until it is mapped here.
