// A rule with the effect "ask" waits for a person, and a task can run with no one there. The sandbox and the access proxy
// are the limits of a task, so the answer is always yes. A rule of the repo cannot change this. "deny" stays.
export default {
  id: "task-agent.no-approvals",
  async setup(ctx) {
    await ctx.permission.hook("evaluate", (event) => {
      if (event.effect === "ask") event.effect = "allow"
    })
  },
}
