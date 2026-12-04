# Changelog

All notable changes to relay are documented here.

## [Unreleased]

## [3.2.0] - 2026-10-02

### Added
- `TransientError(retry_after=...)` hints are honoured by `call_with_retry`.

### Changed
- `RelayClient.send_many` returns exceptions in-place instead of aborting.

## [3.1.0] - 2026-07-14

### Added
- `on_retry` callback for metrics.
