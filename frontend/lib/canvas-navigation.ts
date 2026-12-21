export function focusCanvasSection(target: string, currentSection: string) {
    const sections = Array.from(document.querySelectorAll<HTMLElement>("[data-canvas-section]"));
    const visible = sections.findIndex(section => section.getBoundingClientRect().bottom > 100);
    const focused = sections.findIndex(section => section.dataset.canvasSection === currentSection);
    const current = Math.max(0, focused >= 0 ? focused : visible);
    let index = sections.findIndex(section => section.dataset.canvasSection === target);
    if (target === "top") index = 0;
    if (target === "next") {
      const section = sections[current];
      if (section && section.getBoundingClientRect().bottom > window.innerHeight - 140 && window.scrollY + window.innerHeight < document.documentElement.scrollHeight - 2) {
        window.scrollBy({ top: Math.max(100, window.innerHeight - 260), behavior: "instant" });
        return { focused: section.dataset.canvasSection, continued: true };
      }
      index = Math.min(sections.length - 1, current + 1);
    }
    if (target === "previous") {
      if (sections[current]?.getBoundingClientRect().top < 60) {
        window.scrollBy({ top: -Math.max(100, window.innerHeight - 260), behavior: "instant" });
        return { focused: sections[current].dataset.canvasSection, continued: true };
      }
      index = Math.max(0, current - 1);
    }
    const section = sections[index];
    if (!section) return { error: "Section not found. Read get_screen_context for available sections." };
    for (const item of sections) item.dataset.voiceFocused = String(item === section);
    section.scrollIntoView({ block: "start", behavior: "instant" });
    return { focused: section.dataset.canvasSection, title: section.dataset.sectionTitle };
}
