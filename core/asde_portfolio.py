"""Local portfolio assets for framework-free ASDE portfolio requests."""

from html import escape


def files(task, project):
    if task == "tests":
        return [{"path": "tests/test_site.py", "text": """from html.parser import HTMLParser
from pathlib import Path
import unittest


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sections = set()
        self.links = set()

    def handle_starttag(self, tag, attributes):
        values = dict(attributes)
        if tag == "section" and values.get("id"):
            self.sections.add(values["id"])
        if tag == "a" and values.get("href", "").startswith("#"):
            self.links.add(values["href"][1:])


class PortfolioTests(unittest.TestCase):
    def test_all_sections_are_reachable(self):
        page = Page()
        page.feed(Path("index.html").read_text(encoding="utf-8"))
        expected = {"about", "skills", "projects", "contact"}
        self.assertEqual(page.sections, expected)
        self.assertTrue(expected.issubset(page.links))

    def test_local_assets_and_accessible_motion(self):
        styles = Path("styles.css").read_text(encoding="utf-8")
        script = Path("app.js").read_text(encoding="utf-8")
        self.assertIn("prefers-reduced-motion", styles)
        self.assertIn("focus-visible", styles)
        self.assertIn("renderPortfolio(profile)", script)
        self.assertIn("textContent", script)
"""}]
    title = escape(project if len(project) < 36 else "Personal Portfolio")
    return [
        {"path": "index.html", "text": f"""<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="description" content="Personal portfolio with selected work, skills, and contact information.">
    <title>{title}</title>
    <link rel="stylesheet" href="styles.css">
    <script src="app.js" defer></script>
</head>
<body>
    <a class="skip" href="#about">Skip to content</a>
    <header class="top">
        <a class="identity" href="#about">{title}</a>
        <nav aria-label="Portfolio">
            <a href="#about">About</a>
            <a href="#skills">Skills</a>
            <a href="#projects">Projects</a>
            <a href="#contact">Contact</a>
        </nav>
    </header>
    <main>
        <section id="about" class="intro" aria-labelledby="about-title">
            <p class="label">About</p>
            <h1 id="about-title">{title}</h1>
            <p class="lead" id="bio">A home for my work, interests, and the projects I’m building.</p>
            <div class="actions"><a class="primary" href="#projects">View projects <span aria-hidden="true">↘</span></a>
            <a class="secondary" href="#contact">Get in touch</a></div>
        </section>
        <section id="skills" aria-labelledby="skills-title">
            <h2 id="skills-title">Skills</h2>
            <ul class="skills" id="skill-list"></ul>
            <p class="muted" id="skills-empty">Add your skills in app.js to show them here.</p>
        </section>
        <section id="projects" aria-labelledby="projects-title">
            <h2 id="projects-title">Projects</h2>
            <ul class="projects" id="project-list"></ul>
            <p class="muted empty" id="projects-empty">Add project descriptions and links in app.js.</p>
        </section>
        <section id="contact" aria-labelledby="contact-title">
            <h2 id="contact-title">Contact</h2>
            <p class="muted" id="contact-details">Add your public email address in app.js to enable a contact link.</p>
        </section>
    </main>
    <footer><a href="#about">Back to top ↑</a></footer>
</body>
</html>
"""},
        {"path": "styles.css", "text": """* { box-sizing: border-box; }
:root { color-scheme: dark; font: 100%/1.6 system-ui, sans-serif; background: #101114; color: #f0f0f2; scroll-behavior: smooth; }
body { margin: 0; }
.top, main, footer { width: min(69rem, 100% - 3rem); margin-inline: auto; }
.top { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 1rem; padding-block: 1.4rem; border-block-end: 1px solid #373840; }
nav { display: flex; flex-wrap: wrap; gap: .65rem 1.2rem; }
a { color: inherit; text-underline-offset: .24em; }
nav a, .identity, .actions a { text-decoration: none; }
nav a { color: #c3c4cd; }
nav a:hover, footer a:hover { color: #c5f2c9; }
.identity { font-weight: 700; letter-spacing: -.025em; }
.skip { position: absolute; inset-block-start: .75rem; inset-inline-start: .75rem; transform: translateY(-150%); }
.skip:focus { transform: translateY(0); color: #101114; background: #c5f2c9; padding: .65rem; z-index: 2; }
:focus-visible { outline: 2px solid #c5f2c9; outline-offset: 5px; }
.intro { padding-block: clamp(5rem, 13vw, 11rem); animation: rise .48s ease-out both; }
@keyframes rise { from { opacity: 0; transform: translateY(.6rem); } to { opacity: 1; transform: none; } }
.label { color: #c5f2c9; letter-spacing: .1em; margin: 0 0 .7rem; font-size: .82rem; text-transform: uppercase; }
h1, h2 { letter-spacing: -.055em; line-height: 1.07; }
h1 { font-size: clamp(3.2rem, 9vw, 7rem); max-width: 12ch; margin: 0; overflow-wrap: anywhere; }
h2 { font-size: clamp(2rem, 5vw, 3.2rem); margin: 0 0 1rem; }
.lead, .muted { color: #c3c4cd; }
.lead { font-size: clamp(1rem, 2vw, 1.28rem); max-width: 42rem; margin-block: 1.4rem; }
.actions { display: flex; flex-wrap: wrap; gap: .7rem; margin-block-start: 2rem; }
.actions a { padding: .6rem 1.05rem; border: 1px solid #5c5d69; border-radius: .32rem; transition: background .2s, color .2s; }
.actions .primary { color: #131715; background: #c5f2c9; border-color: #c5f2c9; font-weight: 700; }
.actions a:hover { background: #e8f9e9; color: #101114; }
section:not(.intro) { padding-block: clamp(3rem, 7vw, 5rem); border-block-start: 1px solid #373840; }
.skills, .projects { display: grid; gap: .7rem; padding: 0; list-style: none; }
.skills { display: flex; flex-wrap: wrap; }
.skills li, .projects li { background: #191b20; border: 1px solid #3c3d46; border-radius: .38rem; padding: .65rem 1rem; }
.projects { grid-template-columns: repeat(auto-fit, minmax(min(16rem, 100%), 1fr)); }
.empty { border: 1px dashed #575964; border-radius: .38rem; padding: 1.4rem; }
footer { padding-block: 1.5rem; border-block-start: 1px solid #373840; }
[hidden] { display: none; }
@media (prefers-reduced-motion: reduce) {
    :root { scroll-behavior: auto; }
    .intro { animation: none; }
    .actions a { transition: none; }
}
"""},
        {"path": "app.js", "text": r"""// Add only the public details you want to publish.
const profile = {
    bio: '',
    skills: [],
    projects: [], // Example shape: { title: 'Project name', description: 'What it does', url: 'https://example.com' }
    email: '',
};

function renderPortfolio(data) {
    if (data.bio) document.querySelector('#bio').textContent = data.bio;
    const skillList = document.querySelector('#skill-list');
    skillList.replaceChildren(...data.skills.map((name) => {
        const item = document.createElement('li');
        item.textContent = name;
        return item;
    }));
    document.querySelector('#skills-empty').hidden = data.skills.length > 0;
    const projectList = document.querySelector('#project-list');
    projectList.replaceChildren(...data.projects.map((project) => {
        const item = document.createElement('li');
        const heading = document.createElement('h3');
        heading.textContent = project.title;
        const description = document.createElement('p');
        description.textContent = project.description;
        item.append(heading, description);
        if (/^https:\/\//i.test(project.url || '')) {
            const link = document.createElement('a');
            link.href = project.url;
            link.textContent = 'View project';
            item.append(link);
        }
        return item;
    }));
    document.querySelector('#projects-empty').hidden = data.projects.length > 0;
    if (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(data.email)) {
        const link = document.createElement('a');
        link.href = 'mailto:' + data.email;
        link.textContent = data.email;
        document.querySelector('#contact-details').replaceChildren(link);
    }
}

renderPortfolio(profile);
"""},
    ]
