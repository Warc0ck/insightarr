// The public reference is not a credential. It binds a tab to the session that
// rendered it so a cookie rotation in another tab cannot redirect a write.
let session="";
let generation=0;
export function bindSession(ref=""){
  if(ref===session)return;
  generation++;
  session=ref;
}
export function sessionRef(){return session}
export function sessionHeader():Record<string,string>{
  return session?{"X-Insightarr-Session":session}:{};
}
export async function api(url: string, body?: any, method?: string, signal?: AbortSignal) {
  const started=generation;
  const res = await fetch("/api/" + url, {
    signal,
    method: method || (body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json", "X-Insightarr": "1", ...sessionHeader() },
    body: body ? JSON.stringify(body) : undefined,
  });
  const j = await res.json().catch(() => ({}));
  if(started!==generation)throw Error("Session changed. Refresh and try again.");
  if (!res.ok) {
    if (res.status === 401 && url !== "auth" && session)
      window.dispatchEvent(new Event("signedout"));
    throw Object.assign(Error(typeof j.detail==="string"?j.detail:"Request failed"), {status:res.status});
  }
  return j;
}
