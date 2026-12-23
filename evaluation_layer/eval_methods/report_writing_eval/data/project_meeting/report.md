# Q3 Product Roadmap Review Meeting Report

## Executive Summary

The meeting reviewed onboarding, API migration, load testing, dashboard bugs and app screenshots. The team agreed to simplify the onboarding flow before beta, reducing it from five steps to three, and to use AWS for load testing. (meeting_recording.mp3; sketch.png; notes.txt)

The API migration will use GraphQL for read-only operations in Q3, with write operations deferred to Q4. Mike will assign two developers to onboarding, while David and Mike will set up the load-testing environment. The AWS testing budget and holiday coverage for Lisa remain open questions. No deployments will occur during the holiday freeze from December 23, 2024, at 5:00 PM to January 2, 2025, at 9:00 AM local time. (notes.txt; meeting_recording.mp3; deployment-freeze-policy.pdf, page 1)

## Decisions Made

- **Simplify onboarding** - Simplify the flow before beta because users found it confusing. Mike will assign two developers to the change. (meeting_recording.mp3) The notes record approval to simplify onboarding (notes.txt), and the sketch records a reduction from five steps to three (sketch.png).
- **Phase the API migration** - Use GraphQL for read-only operations in Q3 and defer write operations to Q4. The reason for phasing is not documented (missing: reason for API migration phasing). (notes.txt)
- **Use AWS for load testing** - Use AWS rather than on-premises infrastructure. The reason for this choice is not documented (missing: reason for load-testing platform choice). (notes.txt)

## Action Items

| **Action Item** | **Owner** | **Due Date** | **Priority** |
|---|---|---|---|
| Assign two developers to simplify onboarding from five steps to three (notes.txt). | Mike | Expected by the end of next week (meeting_recording.mp3). | Onboarding priority is not documented (missing: onboarding priority). |
| Provide final app screenshots for the press kit (notes.txt; meeting_recording.mp3). | Lisa | December 18; marketing needs them by December 20 (notes.txt). | Screenshot priority is not documented (missing: screenshot priority). |
| Set up the AWS load-testing environment (notes.txt). | David and Mike | The setup deadline is not documented (missing: AWS setup due date). A meeting is noted for tomorrow (notes.txt). | AWS setup priority is not documented (missing: AWS setup priority). |
| Fix the remaining three critical dashboard bugs (notes.txt; meeting_recording.mp3). | Dev team | Wednesday (notes.txt). | Bug-fix priority is not documented (missing: bug-fix priority). |

## Open Questions

- What is the budget for AWS load testing? (notes.txt)
- Who will cover for Lisa during the holiday break? (notes.txt)
- Is stakeholder approval needed for the API phasing? (notes.txt)

## Next Steps

The immediate focus is on the onboarding changes, app screenshots, dashboard bugs and load testing. The holiday deployment freeze runs from December 23, 2024 at 5:00 PM to January 2, 2025 at 9:00 AM local time. The meeting notes state that no deployments will occur during the freeze. (notes.txt; deployment-freeze-policy.pdf, page 1)

1. Mike will assign two developers to simplify onboarding from five steps to three by the end of next week. Lisa will provide final app screenshots by December 18, ahead of marketing’s December 20 deadline. (meeting_recording.mp3; notes.txt)
2. The development team will fix the remaining three critical dashboard bugs by Wednesday. Before December 23, teams must resolve all critical bugs or document workarounds, review monitoring dashboards, configure alerts, update runbooks, brief on-call engineers and notify customer support of known issues. (notes.txt; deployment-freeze-policy.pdf, page 2)
3. David and Mike will set up an AWS load testing environment and meet about it tomorrow. (notes.txt)
4. The API migration will proceed in phases, with GraphQL read-only operations in Q3 and write operations in Q4. (notes.txt)

The next meeting is scheduled for January 3. (notes.txt)
