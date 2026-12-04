.PHONY: validate fmt

validate:
	python3 tools/validate.py

# Re-indents every manifest with jq. Owned by platform; only run in the
# quarterly "format freeze" window, never as part of a service release.
fmt:
	for f in services/*/deploy.json; do jq . $$f > $$f.tmp && mv $$f.tmp $$f; done
