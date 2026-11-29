export default function Home() {
  return (
    <main>
      <header>
        <span className="wordmark">
          <i aria-hidden="true">▥</i> REEL FOUNDRY
        </span>
      </header>
      <section className="entry">
        <div className="intro">
          <div className="film" aria-hidden="true">
            <span />
            <span />
            <span />
            <span />
            <b />
          </div>
          <h1>
            Reel
            <br />
            <em>Foundry.</em>
          </h1>
          <p>A clipping studio for authorized creator footage.</p>
        </div>
        <div className="auth">
          <h2>From long video to vertical clips</h2>
          <p>
            The studio renders private vertical excerpts from supported source
            catalogs. Highlight selection is available. Captioned batches and a
            browser editor are in development.
          </p>
          <a
            className="source-link"
            href="https://github.com/SourodipC18/reel-foundry-studio"
          >
            View source on GitHub
          </a>
        </div>
      </section>
    </main>
  );
}
