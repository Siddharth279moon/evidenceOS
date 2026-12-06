# Synthetic controller interface standard

This document is fictional and was created for EvidenceOS testing.

## Status interface

Conforming controllers must return a machine-readable health state. The response must
include a revision identifier and a UTC timestamp.

## Environmental guidance

Controllers should be installed between 5 °C and 40 °C unless the project
specification declares a wider rated range.

## Event records

This standard does not prescribe an event-retention period.
