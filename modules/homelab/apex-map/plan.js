export function lastAt(days, time, now) {
  const [hours, minutes] = time.split(":").map(Number);
  for (let back = 0; back < 8; back++) {
    const at = new Date(now.getFullYear(), now.getMonth(), now.getDate() - back, hours, minutes);
    if (at <= now && days.includes(at.getDay())) return at;
  }
  return null;
}

export function plannedOn(wake, off, now) {
  const woke = lastAt(wake.days, wake.time, now);
  const slept = lastAt(off.days, off.time, now);
  return woke !== null && (slept === null || woke > slept);
}

export function matches(query, text) {
  return text.toLowerCase().includes(query.trim().toLowerCase());
}

export function afterSignIn(first, rest, signedIn) {
  const others = async () => {
    if (rest.length && (await signedIn())) {
      for (const frame of rest.splice(0)) frame.src = frame.dataset.src;
    }
  };
  first.addEventListener("load", others);
  return others();
}
