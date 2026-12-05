// Quiz App v1.0 - plain JavaScript, no build step.

const screens = {
  start: document.getElementById("start-screen"),
  quiz: document.getElementById("quiz-screen"),
  score: document.getElementById("score-screen"),
};

const subjectCards = document.querySelectorAll(".subject-card");
const startBtn = document.getElementById("start-btn");
const errorMessage = document.getElementById("error-message");
const subjectLabel = document.getElementById("subject-label");
const scoreSubject = document.getElementById("score-subject");
const progressText = document.getElementById("question-progress");
const progressFill = document.getElementById("progress-fill");
const questionText = document.getElementById("question-text");
const optionsList = document.getElementById("options-list");
const feedback = document.getElementById("feedback");
const nextBtn = document.getElementById("next-btn");
const scoreText = document.getElementById("score-text");
const playAgainBtn = document.getElementById("play-again-btn");

let subject = null; // { id, name } of the picked subject card
let questions = [];
let current = 0;
let score = 0;

function showScreen(name) {
  for (const [key, el] of Object.entries(screens)) {
    el.hidden = key !== name;
  }
}

function selectSubject(card) {
  subject = {
    id: card.dataset.subject,
    name: card.querySelector(".subject-name").textContent,
  };
  subjectCards.forEach((c) => c.setAttribute("aria-pressed", String(c === card)));
  startBtn.disabled = false;
}

function backToStart() {
  subject = null;
  subjectCards.forEach((c) => c.setAttribute("aria-pressed", "false"));
  startBtn.disabled = true;
  showScreen("start");
}

async function startQuiz() {
  if (!subject) return;
  startBtn.disabled = true;
  errorMessage.hidden = true;
  try {
    const res = await fetch("/api/questions");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const all = await res.json();
    questions = all.filter((q) => q.subject === subject.id);
    if (!questions.length) throw new Error(`No questions for ${subject.id}`);
  } catch (err) {
    errorMessage.textContent = "Could not load questions. Is the server running?";
    errorMessage.hidden = false;
    return;
  } finally {
    startBtn.disabled = false;
  }
  current = 0;
  score = 0;
  subjectLabel.textContent = subject.name;
  showScreen("quiz");
  renderQuestion();
}

function renderQuestion() {
  const q = questions[current];
  progressText.textContent = `Question ${current + 1} of ${questions.length}`;
  progressFill.style.width = `${(current / questions.length) * 100}%`;
  questionText.textContent = q.question;

  optionsList.innerHTML = "";
  q.options.forEach((text, i) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "option";
    btn.dataset.testid = `option-${i}`;
    btn.textContent = text;
    btn.addEventListener("click", () => selectAnswer(i));
    optionsList.appendChild(btn);
  });

  feedback.hidden = true;
  nextBtn.hidden = true;
}

function selectAnswer(choice) {
  const q = questions[current];
  const isCorrect = choice === q.answer;
  if (isCorrect) score++;

  [...optionsList.children].forEach((btn, i) => {
    btn.disabled = true;
    if (i === q.answer) btn.classList.add("correct");
    else if (i === choice) btn.classList.add("wrong");
  });

  feedback.textContent = isCorrect
    ? "Correct!"
    : `Wrong. The answer is ${q.options[q.answer]}.`;
  feedback.dataset.result = isCorrect ? "correct" : "wrong";
  feedback.className = `feedback ${isCorrect ? "is-correct" : "is-wrong"}`;
  feedback.hidden = false;

  progressFill.style.width = `${((current + 1) / questions.length) * 100}%`;
  nextBtn.textContent = current === questions.length - 1 ? "See score" : "Next";
  nextBtn.hidden = false;
  nextBtn.focus();
}

function nextQuestion() {
  current++;
  if (current < questions.length) {
    renderQuestion();
  } else {
    showScore();
  }
}

function showScore() {
  scoreSubject.textContent = subject.name;
  scoreText.textContent = `You scored ${score}/${questions.length}`;
  showScreen("score");
}

subjectCards.forEach((card) => card.addEventListener("click", () => selectSubject(card)));
startBtn.addEventListener("click", startQuiz);
nextBtn.addEventListener("click", nextQuestion);
playAgainBtn.addEventListener("click", backToStart);
