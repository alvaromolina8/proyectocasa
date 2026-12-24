document.querySelector("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const error = document.querySelector("#error");
  error.textContent = "";
  try {
    const response = await fetch("/api/entrar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ clave: document.querySelector("#clave").value }),
    });
    if (response.ok) location.replace("/");
    else error.textContent = (await response.json()).error;
  } catch {
    error.textContent = "No hay conexión con el ordenador de casa.";
  }
});
