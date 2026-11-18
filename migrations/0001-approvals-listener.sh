#!/usr/bin/env bash
# Start the listener for approval replies in the ntfy topic (skyard-approvals.service)
systemctl daemon-reload
systemctl enable --now skyard-approvals.service
echo "skyard-approvals.service: $(systemctl is-active skyard-approvals.service)"
echo "For replies, the skyard user and your phone's user need read and write on the topic,"
echo "e.g.: docker exec ntfy ntfy access <phone-user> skyard-approvals rw   (skyard doctor checks it)"
