// The letter in the round account icon. One letter: two Arabic initials joined read as a word
// («مدير الاختبار» → «ما» = "what"). A leading «ال» is skipped («الحاج» → «ح»).
export function initialsOf(name) {
  const w = String(name || "").trim().replace(/^ال(?=\S{2})/, "");
  return w ? w[0] : "؟";
}
