// Quiz App v1.0 - plain JavaScript, no build step.

const screens = {
  start: document.getElementById("start-screen"),
  quiz: document.getElementById("quiz-screen"),
  score: document.getElementById("score-screen"),
  review: document.getElementById("review-screen"),
};

const subjectCards = document.querySelectorAll(".subject-card");
const startBtn = document.getElementById("start-btn");
const errorMessage = document.getElementById("error-message");
const subjectLabel = document.getElementById("subject-label");
const scoreSubject = document.getElementById("score-subject");
const progressText = document.getElementById("question-progress");
const typeBadge = document.getElementById("question-type-badge");
const progressFill = document.getElementById("progress-fill");
const questionText = document.getElementById("question-text");
const optionsList = document.getElementById("options-list");
const hintBtn = document.getElementById("hint-btn");
const feedback = document.getElementById("feedback");
const nextBtn = document.getElementById("next-btn");
const scoreText = document.getElementById("score-text");
const playAgainBtn = document.getElementById("play-again-btn");
const reviewBtn = document.getElementById("review-btn");
const reviewList = document.getElementById("review-list");
const reviewItemTemplate = document.getElementById("review-item-template");
const backToScoreBtn = document.getElementById("back-to-score-btn");

const state = {
  subject: null, // { id, name } of the picked subject card
  questions: [], // questions for the picked subject
  index: 0, // position of the current question in state.questions
  score: 0,
  answered: false, // has the current question been answered?
  removed: [], // option indexes the hint took away on the current question (empty = hint not used)
  answers: [], // value the user picked for each question (option index or true/false)
};

// ---------- Helpers ----------

function currentQuestion() {
  return state.questions[state.index];
}

// Questions without a "type" are multiple choice.
function isTrueFalse(q) {
  return q.type === "truefalse";
}

// MCQ answers are option indexes; True/False answers are booleans.
function choicesFor(q) {
  if (isTrueFalse(q)) {
    return [
      { value: true, label: "True", testid: "option-true" },
      { value: false, label: "False", testid: "option-false" },
    ];
  }
  return q.options.map((label, i) => ({ value: i, label, testid: `option-${i}` }));
}

function showScreen(name) {
  for (const [key, el] of Object.entries(screens)) {
    el.hidden = key !== name;
  }
}

// ---------- Rendering ----------

function renderStart() {
  subjectCards.forEach((card) =>
    card.setAttribute("aria-pressed", String(card.dataset.subject === state.subject?.id))
  );
  startBtn.disabled = !state.subject;
  showScreen("start");
}

function renderQuestion() {
  const q = currentQuestion();
  const total = state.questions.length;

  subjectLabel.textContent = state.subject.name;
  progressText.textContent = `Question ${state.index + 1} of ${total}`;
  progressFill.style.width = `${(state.index / total) * 100}%`;
  questionText.textContent = q.question;
  typeBadge.hidden = !isTrueFalse(q);
  optionsList.classList.toggle("options-tf", isTrueFalse(q));

  optionsList.innerHTML = "";
  choicesFor(q).forEach((choice) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "option";
    btn.dataset.testid = choice.testid;
    btn.textContent = choice.label;
    btn.addEventListener("click", () => selectAnswer(choice));
    optionsList.appendChild(btn);
  });

  hintBtn.hidden = isTrueFalse(q);
  hintBtn.disabled = false;
  feedback.hidden = true;
  nextBtn.hidden = true;
  showScreen("quiz");
}

// Fades out the options the hint removed and uses up the hint for this question.
function renderHint() {
  state.removed.forEach((i) => {
    const btn = optionsList.children[i];
    btn.classList.add("removed");
    btn.disabled = true;
  });
  hintBtn.disabled = true;
}

// Updates the current question in place (no re-render) once it has been answered.
function renderAnswer(picked) {
  const q = currentQuestion();
  const total = state.questions.length;
  const choices = choicesFor(q);
  const isCorrect = picked.value === q.answer;

  [...optionsList.children].forEach((btn, i) => {
    btn.disabled = true;
    if (choices[i].value === q.answer) btn.classList.add("correct");
    else if (choices[i].value === picked.value) btn.classList.add("wrong");
  });

  const rightChoice = choices.find((c) => c.value === q.answer);
  feedback.textContent = isCorrect
    ? "Correct!"
    : `Wrong. The answer is ${rightChoice.label}.`;
  feedback.dataset.result = isCorrect ? "correct" : "wrong";
  feedback.className = `feedback ${isCorrect ? "is-correct" : "is-wrong"}`;
  hintBtn.hidden = true;
  feedback.hidden = false;

  progressFill.style.width = `${((state.index + 1) / total) * 100}%`;
  nextBtn.textContent = state.index === total - 1 ? "See score" : "Next";
  nextBtn.hidden = false;
  nextBtn.focus();
}

function renderScore() {
  scoreSubject.textContent = state.subject.name;
  scoreText.textContent = `You scored ${state.score}/${state.questions.length}`;
  showScreen("score");
}

function renderReview() {
  reviewList.innerHTML = "";
  state.questions.forEach((q, i) => {
    const choices = choicesFor(q);
    const labelOf = (value) => choices.find((c) => c.value === value).label;
    const isCorrect = state.answers[i] === q.answer;

    const row = reviewItemTemplate.content.firstElementChild.cloneNode(true);
    row.classList.add(isCorrect ? "is-correct" : "is-wrong");
    row.dataset.result = isCorrect ? "correct" : "wrong";
    const mark = row.querySelector(".review-mark");
    mark.textContent = isCorrect ? "✓" : "✗";
    mark.setAttribute("aria-label", isCorrect ? "Right" : "Wrong");
    row.querySelector(".review-question").textContent = q.question;
    row.querySelector(".review-yours").textContent = labelOf(state.answers[i]);
    row.querySelector(".review-correct").textContent = labelOf(q.answer);
    reviewList.appendChild(row);
  });
  showScreen("review");
  reviewList.scrollTop = 0; // after showScreen: a hidden list ignores scrollTop
}

// ---------- Actions ----------

function selectSubject(card) {
  state.subject = {
    id: card.dataset.subject,
    name: card.querySelector(".subject-name").textContent,
  };
  renderStart();
}

function backToStart() {
  state.subject = null;
  renderStart();
}

async function startQuiz() {
  if (!state.subject) return;
  startBtn.disabled = true;
  errorMessage.hidden = true;
  try {
    const res = await fetch("/api/questions");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const all = await res.json();
    state.questions = all.filter((q) => q.subject === state.subject.id);
    if (!state.questions.length) throw new Error(`No questions for ${state.subject.id}`);
  } catch (err) {
    errorMessage.textContent = "Could not load questions. Is the server running?";
    errorMessage.hidden = false;
    return;
  } finally {
    startBtn.disabled = false;
  }
  state.index = 0;
  state.score = 0;
  state.answered = false;
  state.removed = [];
  state.answers = [];
  renderQuestion();
}

// Multiple choice only: removes two wrong options at random, once per question.
function useHint() {
  const q = currentQuestion();
  if (state.answered || isTrueFalse(q) || state.removed.length) return;
  const wrong = q.options.map((_, i) => i).filter((i) => i !== q.answer);
  const keep = wrong[Math.floor(Math.random() * wrong.length)];
  state.removed = wrong.filter((i) => i !== keep);
  renderHint();
}

function selectAnswer(choice) {
  if (state.answered || state.removed.includes(choice.value)) return;
  state.answered = true;
  state.answers[state.index] = choice.value;
  if (choice.value === currentQuestion().answer) state.score++;
  renderAnswer(choice);
}

function nextQuestion() {
  state.index++;
  state.answered = false;
  state.removed = [];
  if (state.index < state.questions.length) {
    renderQuestion();
  } else {
    renderScore();
  }
}

subjectCards.forEach((card) => card.addEventListener("click", () => selectSubject(card)));
startBtn.addEventListener("click", startQuiz);
hintBtn.addEventListener("click", useHint);
nextBtn.addEventListener("click", nextQuestion);
playAgainBtn.addEventListener("click", backToStart);
reviewBtn.addEventListener("click", renderReview);
backToScoreBtn.addEventListener("click", renderScore);
