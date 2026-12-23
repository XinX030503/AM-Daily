export function createWorker(request = (...args) => fetch(...args)) {
  return {
    async scheduled(event, env) {
      const repo = env.GITHUB_REPOSITORY?.trim();
      const ref = env.GITHUB_REF?.trim();
      const token = env.GITHUB_DISPATCH_TOKEN?.trim();
      if (!repo || !/^[\w.-]+\/[\w.-]+$/.test(repo) || !ref || !token) {
        throw new Error("Set GITHUB_REPOSITORY, GITHUB_REF and the GITHUB_DISPATCH_TOKEN secret.");
      }
      if (repo.split("/").some((part) => part === "." || part === "..")) {
        throw new Error("Invalid GitHub repository.");
      }
      const [owner, name] = repo.split("/").map(encodeURIComponent);
      const url = `https://api.github.com/repos/${owner}/${name}/actions/workflows/external_schedule.yml/dispatches`;
      const response = await request(url, {
        method: "POST",
        headers: {
          Accept: "application/vnd.github+json",
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          "User-Agent": "AM-Daily-Cron",
          "X-GitHub-Api-Version": "2022-11-28",
        },
        redirect: "error",
        signal: AbortSignal.timeout(15_000),
        body: JSON.stringify({ ref }),
      });
      if (!response.ok) {
        throw new Error(`GitHub workflow dispatch failed (HTTP ${response.status}).`);
      }
      console.log(JSON.stringify({
        event: "workflow_dispatch_accepted",
        scheduledTime: new Date(event.scheduledTime).toISOString(),
        status: response.status,
      }));
    },
  };
}

export default createWorker();
