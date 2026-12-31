/** GitHub's own machines cannot reach an address like this. */
export function isPrivateAddress(origin: string): boolean {
  const host = new URL(origin).hostname;
  return /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.|\[)/.test(host) || !host.includes('.') || host.endsWith('.local');
}

export interface Triggers {
  /** On a push to this branch; '' means never. */
  branch: string;
  pullRequests: boolean;
}

/** What git allows in the name of a branch, without anything that has a meaning in YAML. */
export const isBranch = (name: string) => /^[A-Za-z0-9][\w./-]*$/.test(name);

/** The workflow for .github/workflows/webtester.yml. The key stays in the secrets of the repository. */
export function workflowFile(origin: string, { branch, pullRequests }: Triggers): string {
  const on = [...(isBranch(branch) ? ['  push:', `    branches: [${branch}]`] : []), ...(pullRequests ? ['  pull_request:'] : []), '  workflow_dispatch:'];
  return `name: WebTester

on:
${on.join('\n')}

permissions:
  pull-requests: write

jobs:
  tests:
    runs-on: ${isPrivateAddress(origin) ? 'self-hosted' : 'ubuntu-latest'}
    timeout-minutes: 60
    steps:
      - name: Run the approved tests
        shell: bash
        env:
          WEBTESTER_KEY: \${{ secrets.WEBTESTER_KEY }}
          GITHUB_TOKEN: \${{ github.token }}
          PULL_REQUEST: \${{ github.event.pull_request.number }}
          SERVER: ${origin}/api/api/v1/ci/runs
          PAGE: ${origin}
        run: |
          set -euo pipefail
          ask() { curl -sS --fail-with-body -H "Authorization: Bearer $WEBTESTER_KEY" "$@"; }
          github() { curl -sS --fail -H "Authorization: Bearer $GITHUB_TOKEN" -H "Accept: application/vnd.github+json" --data-binary @- "$@"; }
          comment_url=""
          # Writes one comment under the pull request and keeps it up to date.
          comment() {
            [ -n "$PULL_REQUEST" ] || return 0
            text=$(ask "$SERVER?ids=$ids&format=comment&page=$PAGE") || return 0
            if [ -n "$comment_url" ]; then
              github -X PATCH "$comment_url" <<< "$text" > /dev/null || true
            else
              made=$(github "$GITHUB_API_URL/repos/$GITHUB_REPOSITORY/issues/$PULL_REQUEST/comments" <<< "$text") || { echo "The comment could not be written."; return 0; }
              comment_url=$(grep -oE 'https?://[^"]+/issues/comments/[0-9]+' <<< "$made" | head -n 1) || true
            fi
          }
          ids=$(ask -X POST "$SERVER?format=text")
          echo "Started run $ids"
          while true; do
            comment
            sleep 10
            result=$(ask --retry 5 "$SERVER?ids=$ids&format=text")
            status=$(head -n 1 <<< "$result")
            [ "$status" = running ] || break
          done
          comment
          tail -n +2 <<< "$result" | tee -a "$GITHUB_STEP_SUMMARY"
          [ "$status" = passed ]
`;
}
