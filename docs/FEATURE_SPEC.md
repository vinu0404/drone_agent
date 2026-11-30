# Feature spec: Drone Security Analyst Agent

## Value to property owners
A docked drone patrols the property on a schedule. Today someone has to watch the feed live or scrub hours of video after an incident. The Drone Security Analyst Agent does that watching:

- **Instant alerts** when something matters: a person loitering at the gate at night, a vehicle in a restricted area, a low drone battery. Alerts reach the operator in seconds and say what, where and when.
- **A searchable memory of every patrol.** Every frame is indexed by time, zone, object and description, so "show all truck events today" or "when did the blue pickup first arrive?" takes seconds instead of hours of video.
- **Patterns no single frame shows**, e.g. "the same blue Ford F150 entered twice today", found by re-identifying people and vehicles across visits.
- **A security analyst to talk to.** Ask follow-up questions in plain language. Every answer cites the frames it is based on and recommends what to do next.

In short: it **turns hours of drone footage into a handful of trustworthy, actionable alerts and answers.**

## Key requirements
1. **Detect, log and index.** Every person and vehicle seen by the drone is logged with context (attributes, zone, time, drone position), and every frame is indexed so it can be queried by time, zone, object, attribute or free text.
   - Example log: `Blue Ford F150 spotted at garage, 12:00.`
2. **Real-time rule-based alerts.** Predefined security rules (loitering, restricted zone, night activity, repeated vehicle) and drone-safety rules (low battery, geofence breach, altitude limit, GPS or link loss) fire within a second of the triggering observation, with no duplicate alerts for the same ongoing incident.
   - Example alert: `Person loitering at main gate, 00:01.`
3. **Grounded answers across the whole patrol.** A chat agent answers questions and follow-ups about any part of the footage, using summaries and the frame index rather than guesses. Every answer cites frame or alert IDs and ends with recommended actions.
