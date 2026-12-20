const taskForm = document.querySelector("#task-form");
if (taskForm) {
  const project = taskForm.elements.project_id;
  const hint = document.querySelector("#project-dates");
  const readableDate = (date) => date.split("-").reverse().join(".");
  function showProjectDates() {
    const option = project.selectedOptions[0];
    if (option?.dataset.start) {
      hint.textContent = `Период проекта: ${readableDate(option.dataset.start)} — ${readableDate(option.dataset.end)}.`;
    } else {
      hint.textContent = "";
    }
  }
  project.addEventListener("change", showProjectDates);
  showProjectDates();
}
