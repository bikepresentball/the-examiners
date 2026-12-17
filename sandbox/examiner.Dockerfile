# The Examiners - Examiner sandbox image (built and run by OpenShell)
FROM alpine:3.20

# tools the Examiner uses to read evidence
RUN apk add --no-cache curl coreutils python3

# the mock estate, baked in as the only evidence
COPY estate/ /estate/

# wall probes: run inside a sandbox to prove the policy holds
COPY walltest.sh /usr/local/bin/examiners-walltest
RUN chmod 755 /usr/local/bin/examiners-walltest

# the Examiner's notebook
WORKDIR /sandbox
RUN mkdir -p /sandbox/verdicts && chown -R 1000:1000 /sandbox

# the estate is evidence: readable by all, writable by nobody
RUN chmod -R a+rX /estate && chmod -R a-w /estate
