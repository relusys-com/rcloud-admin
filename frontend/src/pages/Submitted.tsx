// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { Link, useLocation } from 'react-router-dom'
import Layout from '../components/Layout'

export default function Submitted() {
  const id = new URLSearchParams(useLocation().search).get('id')
  return (
    <Layout>
      <div className="rc-glass p-8 text-center">
        <h1 className="mb-2 text-2xl font-bold">Request received</h1>
        <p className="text-slate-400">Our team will review your details and get back to you.</p>
        {id && <p className="mt-4 text-sm">Your reference: <code className="font-mono text-cyan-400">{id}</code></p>}
        <Link to="/onboard" className="btn btn-primary mt-6">Back to register</Link>
      </div>
    </Layout>
  )
}
