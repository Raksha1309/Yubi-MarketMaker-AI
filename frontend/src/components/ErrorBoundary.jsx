import { Component } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, errorMessage: "" };
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      errorMessage: error?.message || "Unexpected rendering failure occurred.",
    };
  }

  componentDidCatch(error) {
    if (typeof this.props.onError === "function") {
      this.props.onError(error);
    }
  }

  handleReset = () => {
    this.setState({ hasError: false, errorMessage: "" });
    if (typeof this.props.onReset === "function") {
      this.props.onReset();
    }
  };

  render() {
    if (this.state.hasError) {
      return (
        <section className="glass-card error-boundary-card" role="alert">
          <div className="panel-header">
            <h2 className="panel-title">
              <AlertTriangle size={18} className="text-negative" />
              <span>Terminal View Recovery</span>
            </h2>
            <span className="badge badge--negative">UI Exception Caught</span>
          </div>
          <p className="text-muted" style={{ marginTop: 0 }}>
            A visualization panel encountered an unexpected error without interrupting the backend
            engine: <code className="mono">{this.state.errorMessage}</code>
          </p>
          <div style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
            <button type="button" className="btn-primary" onClick={this.handleReset}>
              <RotateCcw size={14} />
              <span>Recover View</span>
            </button>
          </div>
        </section>
      );
    }
    return this.props.children;
  }
}

