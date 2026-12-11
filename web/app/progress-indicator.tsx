export default function ProgressIndicator({
  label,
  value = null,
}: {
  label: string;
  value?: number | null;
}) {
  return (
    <div className="progress-indicator">
      <div className="progress-heading">
        <span className="progress-light" aria-hidden="true" />
        <span role="status">{label}</span>
        {value !== null ? (
          <span className="progress-percent" aria-hidden="true">{value}%</span>
        ) : null}
      </div>
      <div
        className="progress-track"
        role="progressbar"
        aria-label={label}
        aria-valuenow={value ?? undefined}
      >
        {value === null ? (
          <span className="progress-sweep" aria-hidden="true" />
        ) : (
          <span className="progress-fill" style={{ width: `${value}%` }} aria-hidden="true" />
        )}
      </div>
    </div>
  );
}
