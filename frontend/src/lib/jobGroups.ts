import type { JobView } from "./types";

export function findVacancy(results: JobView[], id: string | null) {
  if (!id) return;
  for (const result of results) {
    if (result.id === id) return result;
    const other = result.alternatives?.find((job) => job.id === id);
    if (other) return other;
  }
}

// Keep the server's location groups intact. Only combine additional results when
// the full title and offer type agree and each vacancy can be distinguished.
export function groupJobs(results: JobView[]) {
  const groups: JobView[][] = [];
  const byTitle = new Map<string, JobView[]>();
  for (const job of results) {
    const members = [job, ...(job.alternatives ?? [])];
    const title = job.title.trim().toLowerCase().replace(/\s+/g, " ");
    const specific = /\p{L}{3,}.*\s+\p{L}{3,}/u.test(title);
    if (job.family_title || !specific || job.is_staffing_agency || !job.location_names.length) {
      groups.push(members);
      continue;
    }
    const key = job.offer_type + ":" + title;
    const group = byTitle.get(key);
    if (!group) {
      byTitle.set(key, members);
      groups.push(members);
    } else if (
      members.some((m) =>
        group.some(
          (g) => g.company_name === m.company_name && g.location_label === m.location_label,
        ),
      )
    ) {
      groups.push(members);
    } else {
      group.push(...members);
    }
  }
  return groups;
}

export function location(job: JobView) {
  return job.location_label + (job.distance_km == null ? "" : `, ${job.distance_km} km`);
}

export function describeGroup(jobs: JobView[]) {
  const companies = new Set(jobs.map((job) => job.company_name));
  const places = new Set(jobs.flatMap((job) => job.location_names));
  const nearest = Math.min(...jobs.map((job) => job.distance_km ?? Infinity));
  const multi = companies.size > 1;
  const variants = [...new Set(jobs.map((j) => j.title_variant).filter(Boolean))];
  const label =
    variants.length > 1
      ? jobs[0].company_name +
        " · " +
        variants.slice(0, 3).join(", ") +
        (variants.length > 3 ? " +" + (variants.length - 3) + " weitere" : "")
      : multi
        ? `${companies.size} Firmen`
        : `${jobs[0].company_name}, ${places.size} ${places.size === 1 ? "Standort" : "Standorte"}`;
  const best = Math.max(...jobs.map((job) => job.ranking?.similarity ?? -Infinity));
  return {
    multi,
    label: label + (Number.isFinite(nearest) ? `, ab ${nearest} km` : ""),
    score: Number.isFinite(best) ? `bis ${Math.round(best * 100)} %` : "",
  };
}
