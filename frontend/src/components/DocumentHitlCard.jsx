import { useState } from 'react';

/**
 * Interactive Human-in-the-Loop (HITL) confirmation card for the final project summary.
 *
 * Displays the full summary text so the user can:
 * 1. Click "Correct" to approve and submit the summary as-is.
 * 2. Click "Edit" to directly edit the summary text in a textarea and approve it.
 * 3. Or type free text in the chat input below to ask the assistant for changes.
 */
export function DocumentHitlCard({ hitlRequest, disabled = false, onApproveDocument }) {
  const initialDraft = hitlRequest?.draft_text || '';
  const [isEditing, setIsEditing] = useState(false);
  const [editedText, setEditedText] = useState(initialDraft);

  const handleApproveAsIs = () => {
    if (disabled || !initialDraft.trim()) return;
    onApproveDocument(initialDraft);
  };

  const handleStartEdit = () => {
    if (disabled) return;
    setEditedText(initialDraft);
    setIsEditing(true);
  };

  const handleApproveEdited = (e) => {
    e.preventDefault();
    const trimmed = editedText.trim();
    if (disabled || !trimmed) return;
    onApproveDocument(trimmed);
  };

  const renderFormattedLine = (line, index) => {
    const boldRegex = /\*\*(.*?)\*\*/g;
    const parts = [];
    let lastIndex = 0;
    let match;

    while ((match = boldRegex.exec(line)) !== null) {
      if (match.index > lastIndex) parts.push(line.substring(lastIndex, match.index));
      parts.push(<strong key={match.index}>{match[1]}</strong>);
      lastIndex = boldRegex.lastIndex;
    }
    if (lastIndex < line.length) parts.push(line.substring(lastIndex));
    return (
      <span key={index}>
        {parts.length > 0 ? parts : line}
        <br />
      </span>
    );
  };

  return (
    <div className="address-hitl-card document-hitl-card" role="region" aria-label="Confirm project summary">
      <div className="address-hitl-header">
        <span className="address-hitl-badge">📄 Confirm Project Summary</span>
      </div>

      {!isEditing ? (
        <div className="address-hitl-body">
          <div className="document-hitl-preview">
            {initialDraft.split('\n').map((line, idx) => renderFormattedLine(line, idx))}
          </div>
          <div className="address-hitl-actions">
            <button
              type="button"
              className="address-hitl-btn primary"
              onClick={handleApproveAsIs}
              disabled={disabled}
            >
              ✓ Correct
            </button>
            <button
              type="button"
              className="address-hitl-btn secondary"
              onClick={handleStartEdit}
              disabled={disabled}
            >
              ✎ Edit
            </button>
          </div>
        </div>
      ) : (
        <form onSubmit={handleApproveEdited} className="document-hitl-edit-form">
          <textarea
            className="document-hitl-textarea"
            rows={8}
            value={editedText}
            onChange={(e) => setEditedText(e.target.value)}
            disabled={disabled}
            aria-label="Edit project summary"
            autoFocus
          />
          <div className="address-hitl-actions">
            <button
              type="submit"
              className="address-hitl-btn primary"
              disabled={disabled || !editedText.trim()}
            >
              ✓ Approve & Save
            </button>
            <button
              type="button"
              className="address-hitl-btn secondary"
              onClick={() => setIsEditing(false)}
              disabled={disabled}
            >
              Cancel
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
