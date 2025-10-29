from flask import Flask
import os
import subprocess

app = Flask(__name__)

@app.route('/trigger')
def trigger_agent():
    # Run the agent script
    result = subprocess.run(['python', 'spx_agent.py'], capture_output=True, text=True)
    return f"Agent triggered: {result.stdout}\nErrors: {result.stderr}", 200

if __name__ == "__main__":
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
