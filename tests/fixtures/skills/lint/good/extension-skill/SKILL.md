---
name: extension-skill
description: Checks a fixture thing. Use when a fixture needs checking.
metadata:
  version: "1.0"
  pinpals:
    emoji: "x"
    always: false
    requires:
      bins:
        - gh
    install:
      - kind: brew
        package: gh
  openclaw:
    requires:
      anyBins: [psql, pgcli]
---

# Fixture

The two extension blocks HyperRelay's skill reader dispatches on may hold a mapping.
