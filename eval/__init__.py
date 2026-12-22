"""The eval harness: runs user requests against a deployment and grades what it did.

It reaches the server over HTTP and /mcp only and never imports `twiggy`, so it grades a
deployment the way an outside tester would. Start with `eval.run`.
"""
