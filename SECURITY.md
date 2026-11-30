# Security policy

## Reporting a weakness

Report a security weakness in this repository privately: on its **Security** tab choose
**Report a vulnerability**, or open
<https://github.com/NCF-public/gaik-toolkit-configuration-wizard-v2/security/advisories/new>.
Do not open a public issue, pull request or discussion about it.

Say what is affected (the component and the commit or release), how to reproduce it and
what someone could do with it. Use synthetic data only: do not attach personal data,
customer documents or credentials. The maintainers answer in the advisory, and the fix
and its disclosure are agreed there.

We aim to acknowledge a report within 5 working days.

## Scope

In scope, as code in this repository:

- the Solution Wizard V2 API and its agent runner (`implementation_layer/wizard_api/`)
- the Solution Wizard V2 web app (`implementation_layer/solution_wizard_v2/`)
- the sandbox that runs generated proof-of-concept code, and the deployment files
  (`implementation_layer/deploy/`)
- the monitoring stack (`gaik-aiops/`)

Out of scope:

- The gaik library, the toolkit demo app and the first Solution Wizard. Report those to
  the upstream project:
  <https://github.com/GAIK-project/gaik-toolkit/security/advisories/new>.
- Weaknesses in the model providers, the hosting platform and other services the wizard
  calls. Report those to the provider.

## Testing

Test against a local copy of the stack (`implementation_layer/WIZARD-DEV.md`), not
against a hosted environment. Hosted environments serve the project's users and are not
open for security testing. If you come across a weakness in one, stop and report what you
saw without trying it further.

## Supported versions

Security fixes go into `develop` and the next `wizard-v2-0.x.y` release. Use the latest
release; earlier releases do not get separate fixes.
