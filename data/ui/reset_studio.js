/* ============================================================
   AURA — Cognitive Restart Studio
   1. Tactical Chess Puzzle Engine (15 verified Mate-in-1 & Mate-in-2 puzzles)
   2. Constellation Drift & 60s Neuro-Reset Canvas (Creative Focus Reset)
   3. Procedural Unique-Solution 9x9 Sudoku Generator
   ============================================================ */

(function () {
  'use strict';

  let currentActivity = null; // 'chess' | 'creative' | 'sudoku' | null

  // ==========================================================
  // MODAL NAVIGATION
  // ==========================================================
  window.openRestartStudio = function () {
    const modal = document.getElementById('restartStudioModal');
    if (!modal) return;
    modal.style.display = 'flex';
    modal.setAttribute('aria-hidden', 'false');
    window.backToRestartChooser();
  };

  window.closeRestartStudio = function () {
    cleanupAllActivities();
    currentActivity = null;
    const modal = document.getElementById('restartStudioModal');
    if (!modal) return;
    modal.style.display = 'none';
    modal.setAttribute('aria-hidden', 'true');
  };

  window.backToRestartChooser = function () {
    cleanupAllActivities();
    currentActivity = null;
    const chooser = document.getElementById('restartChooserView');
    const activityView = document.getElementById('restartActivityView');
    if (chooser) chooser.style.display = 'flex';
    if (activityView) activityView.style.display = 'none';
  };

  window.selectRestartActivity = function (mode) {
    cleanupAllActivities();
    currentActivity = mode;

    const chooser = document.getElementById('restartChooserView');
    const activityView = document.getElementById('restartActivityView');
    const titleBadge = document.getElementById('activityTitleBadge');

    if (chooser) chooser.style.display = 'none';
    if (activityView) activityView.style.display = 'flex';

    ['chessWorkspace', 'creativeWorkspace', 'sudokuWorkspace', 'imageryWorkspace'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.style.display = 'none';
    });

    if (mode === 'chess') {
      if (titleBadge) titleBadge.textContent = '♟ TACTICAL CHESS PUZZLE';
      document.getElementById('chessWorkspace').style.display = 'block';
      if (!chessState.currentPuzzle) {
        window.chessLoadRandom(false);
      } else {
        renderChessBoard();
      }
    } else if (mode === 'creative') {
      if (titleBadge) titleBadge.textContent = '✦ CONSTELLATION DRIFT · NEURO-RESET';
      document.getElementById('creativeWorkspace').style.display = 'block';
      startCreativeReset();
    } else if (mode === 'sudoku') {
      if (titleBadge) titleBadge.textContent = '▦ PROCEDURAL SUDOKU';
      document.getElementById('sudokuWorkspace').style.display = 'block';
      if (!sudokuState.solution.length) {
        window.sudokuNewGame('quick');
      } else {
        startSudokuTimer();
        renderSudokuGrid();
      }
    } else if (mode === 'imagery') {
      if (titleBadge) titleBadge.textContent = '✦ WARM COZY NATURE & SUNSET SANCTUARY';
      const ws = document.getElementById('imageryWorkspace');
      if (ws) ws.style.display = 'block';
      startImageryViewer();
    }
  };

  function cleanupAllActivities() {
    stopCreativeReset();
    stopSudokuTimer();
    stopImageryViewer();
  }

  document.addEventListener('keydown', (e) => {
    const modal = document.getElementById('restartStudioModal');
    if (!modal || modal.style.display !== 'flex') return;

    if (e.key === 'Escape') {
      e.preventDefault();
      if (currentActivity) {
        window.backToRestartChooser();
      } else {
        window.closeRestartStudio();
      }
      return;
    }

    if (currentActivity === 'imagery') {
      if (e.key === 'ArrowLeft') {
        e.preventDefault();
        window.imageryPrevScene(true);
      } else if (e.key === 'ArrowRight' || e.key === ' ') {
        e.preventDefault();
        window.imageryNextScene(true);
      }
      return;
    }

    if (currentActivity === 'sudoku') {
      const tag = document.activeElement ? document.activeElement.tagName : '';
      if (tag !== 'INPUT' && tag !== 'TEXTAREA' && tag !== 'SELECT') {
        handleSudokuKeydown(e);
      }
    }
  });

  // ==========================================================
  // 1. CHESS PUZZLE ENGINE & VERIFIED TACTICAL BANK
  // ==========================================================
  const CHESS_PUZZLES = [
    // Verified Mate in 1
    {
      id: 'm1_back_rank',
      title: 'Back Rank Strike',
      category: 'Mate in 1',
      fen: '6k1/5ppp/8/8/8/8/1Q3PPP/6K1 w - - 0 1',
      solution: ['b2b8'],
      hint: 'Black forgot to give their king an escape square (luft). Strike the 8th rank.',
    },
    {
      id: 'm1_arabian',
      title: 'Arabian Corner Mate',
      category: 'Mate in 1',
      fen: '7k/8/5N2/8/8/8/6R1/6K1 w - - 0 1',
      solution: ['g2g8'],
      hint: 'Your Knight already covers h7 and g8. Slide the Rook to seal the corner.',
    },
    {
      id: 'm1_fools',
      title: 'Diagonal Shatter',
      category: 'Mate in 1',
      fen: 'rnbqkbnr/pppp1ppp/8/4p3/6P1/5P2/PPPPP2P/RNBQKBNR b KQkq - 0 2',
      solution: ['d8h4'],
      hint: 'White opened the e1-h4 diagonal completely. Unleash the Black Queen.',
    },
    {
      id: 'm1_scholars',
      title: "Scholar's Finish",
      category: 'Mate in 1',
      fen: 'r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4',
      solution: ['h5f7'],
      hint: 'Both your Bishop and Queen aim straight at the weakest pawn near the King.',
    },
    {
      id: 'm1_smothered',
      title: 'Pure Smothered Mate',
      category: 'Mate in 1',
      fen: '6rk/6pp/8/6N1/8/8/6Q1/6K1 w - - 0 1',
      solution: ['g5f7'],
      hint: 'The Black King is trapped by its own pieces—leap into f7 with the Knight.',
    },
    {
      id: 'm1_rook_bishop',
      title: 'Rook & Bishop Trap',
      category: 'Mate in 1',
      fen: '6k1/5p1p/5B2/8/8/8/8/4R1K1 w - - 0 1',
      solution: ['e1e8'],
      hint: 'Your Bishop cuts off f8 and h8. Deliver the lethal check on the back rank.',
    },
    {
      id: 'm1_black_corridor',
      title: 'Black Corridor Finisher',
      category: 'Mate in 1',
      fen: '6k1/5ppp/8/8/8/1q6/5PPP/6K1 b - - 0 1',
      solution: ['b3b1'],
      hint: 'White is completely bottled in behind three pawns. Drop to the 1st rank.',
    },
    {
      id: 'm1_promo',
      title: 'Queen Promotion Mate',
      category: 'Mate in 1',
      fen: '6k1/4Pppp/8/8/8/8/5R2/6K1 w - - 0 1',
      solution: ['e7e8q'],
      hint: 'Push the e7 pawn to promote with an instant back-rank checkmate!',
    },
    // Verified Sound Forced Mate in 2
    {
      id: 'm2_opera',
      title: "Morphy's Opera Sacrifice",
      category: 'Mate in 2',
      fen: '4kb1r/p2n1ppp/4q3/4p1B1/4P3/1Q6/PPP2PPP/2KR4 w k - 1 16',
      solution: ['b3b8', 'd7b8', 'd1d8'],
      hint: 'Sacrifice the Queen on b8 to deflect the Knight, then swing your Rook to d8!',
    },
    {
      id: 'm2_philidor',
      title: "Philidor's Smothered Mate",
      category: 'Mate in 2',
      fen: '5r1k/6pp/7N/8/8/1Q6/8/6K1 w - - 0 1',
      solution: ['b3g8', 'f8g8', 'h6f7'],
      hint: 'Force the Rook onto g8 with a Queen sacrifice, then smother the King on f7.',
    },
    {
      id: 'm2_boden',
      title: "Boden's Cross-Fire",
      category: 'Mate in 2',
      fen: '2kr4/pp1n4/2p5/8/8/2Q3B1/P3B3/6K1 w - - 0 1',
      solution: ['c3c6', 'b7c6', 'e2a6'],
      hint: 'Shatter the King shelter with Qxc6+, opening the fatal diagonal for Ba6#!',
    },
    {
      id: 'm2_anastasia',
      title: "Anastasia's Sacrifice",
      category: 'Mate in 2',
      fen: '5r1k/4N1pp/8/8/8/8/4Q2R/6K1 w - - 0 1',
      solution: ['h2h7', 'h8h7', 'e2h5'],
      hint: 'Drag the King out with Rxh7+, then deliver checkmate along the h-file!',
    },
    {
      id: 'm2_underdefense',
      title: 'Overloaded Defender',
      category: 'Mate in 2',
      fen: '3r2k1/5ppp/8/8/8/8/4QPPP/4R1K1 w - - 0 1',
      solution: ['e2e8', 'd8e8', 'e1e8'],
      hint: 'Two heavy pieces aligned on the e-file overwhelm the lone d8 Rook.',
    },
    {
      id: 'm2_black_combo',
      title: "Black's Battery Combo",
      category: 'Mate in 2',
      fen: '6k1/5ppp/8/8/3q4/8/2r2PPP/3R2K1 b - - 0 1',
      solution: ['d4f2', 'g1h1', 'f2g2'],
      hint: 'Your c2 Rook quietly defends f2—strike f2+ with the Queen first!',
    },
    {
      id: 'm2_promo_deflect',
      title: 'Promotion Deflection',
      category: 'Mate in 2',
      fen: '3r2k1/4Pppp/8/8/8/8/5PPP/4R1K1 w - - 0 1',
      solution: ['e7e8q', 'd8e8', 'e1e8'],
      hint: 'Promote on e8 to pull the defending Rook off the back rank, then recapture!',
    },
  ];

  // Minimal clean Staunton SVG paths (vector accuracy across every OS/browser)
  const PIECE_SVGS = {
    p: '<svg viewBox="0 0 45 45"><path d="M22.5 9c-2.21 0-4 1.79-4 4 0 .89.29 1.71.78 2.38C17.33 16.5 16 18.59 16 21c0 2.03.94 3.84 2.41 5.03-3 1.06-7.41 5.55-7.41 13.47h23c0-7.92-4.41-12.41-7.41-13.47 1.47-1.19 2.41-3 2.41-5.03 0-2.41-1.33-4.5-3.28-5.62.49-.67.78-1.49.78-2.38 0-2.21-1.79-4-4-4z" stroke-width="1.8" stroke-linecap="round"/></svg>',
    r: '<svg viewBox="0 0 45 45"><g stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 39h27v-3H9v3zM12 36v-4h21v4H12zM11 14V9h4v2h5V9h5v2h5V9h4v5"/><path d="M34 14l-3 3H14l-3-3"/><path d="M31 17v12.5H14V17"/><path d="M31 29.5l1.5 2.5h-20l1.5-2.5"/><path d="M11 14h23" fill="none"/></g></svg>',
    n: '<svg viewBox="0 0 45 45"><g stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M 22,10 C 32.5,11 38.5,18 38,39 L 15,39 C 15,30 25,32.5 23,18"/><path d="M 24,18 C 24.38,20.91 18.45,25.37 16,27 C 13,29 13.18,31.34 11,31 C 9.958,30.06 12.41,27.96 11,28 C 10,28 11.19,29.23 10,30 C 9,30 5.997,31 6,26 C 6,24 12,14 12,14 C 12,14 13.89,12.1 14,10.5 C 13.27,9.506 13.5,8.5 13.5,7.5 C 14.5,6.5 16.5,10 16.5,10 L 18.5,10 C 18.5,10 19.28,8.008 21,7 C 22,7 22,10 22,10"/></g></svg>',
    b: '<svg viewBox="0 0 45 45"><g stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 36c3.39-.97 10.11.43 13.5-2 3.39 2.43 10.11 1.03 13.5 2 0 0 1.65.54 3 2-.68.97-1.65.99-3 .5-3.39-.97-10.11.46-13.5-1-3.39 1.46-10.11.03-13.5 1-1.35.49-2.32.47-3-.5 1.35-1.94 3-2 3-2z"/><path d="M15 32c2.5 2.5 12.5 2.5 15 0 .5-1.5 0-2 0-2 0-2.5-2.5-4-2.5-4 5.5-1.5 6-11.5-5-15.5-11 4-10.5 14-5 15.5 0 0-2.5 1.5-2.5 4 0 0-.5.5 0 2z"/><circle cx="22.5" cy="8" r="2.5"/></g></svg>',
    q: '<svg viewBox="0 0 45 45"><g stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="12" r="2.5"/><circle cx="14" cy="9" r="2.5"/><circle cx="22.5" cy="8" r="2.5"/><circle cx="31" cy="9" r="2.5"/><circle cx="39" cy="12" r="2.5"/><path d="M9 26c8.5-1.5 21-1.5 27 0l2.5-12.5L31 25l-.3-14.1-5.2 13.6-3-14.5-3 14.5-5.2-13.6L14 25 6.5 13.5 9 26z"/><path d="M9 26c0 2 1.5 2 2.5 4 1 1.5 1 1 .5 3.5-1.5 1-1.5 2.5-1.5 2.5-1.5 1.5.5 2.5.5 2.5 6.5 1 16.5 1 23 0 0 0 1.5-1 0-2.5 0 0 .5-1.5-1-2.5-.5-2.5-.5-2 .5-3.5 1-2 2.5-2 2.5-4-8.5-1.5-18.5-1.5-27 0z"/></g></svg>',
    k: '<svg viewBox="0 0 45 45"><g stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22.5 11.63V6M20 8h5" fill="none"/><path d="M22.5 25s4.5-7.5 3-10.5c0 0-1-2.5-3-2.5s-3 2.5-3 2.5c-1.5 3 3 10.5 3 10.5"/><path d="M11.5 37c5.5 3.5 15.5 3.5 21 0v-7s9-4.5 6-10.5c-4-6.5-13.5-3.5-16 4V27v-3.5c-3.5-7.5-13-10.5-16-4-3 6 5 10 5 10V37z"/></g></svg>',
  };

  const chessState = {
    currentPuzzle: null,
    board: {},
    turn: 'w',
    playerColor: 'w',
    selectedSq: null,
    legalTargets: [],
    lastMove: null,
    stepIdx: 0,
    solvedCount: 0,
    status: 'playing', // 'playing' | 'waiting_opp' | 'solved'
    hintActive: false,
  };

  function parseFen(fen) {
    const parts = fen.split(' ');
    const rows = parts[0].split('/');
    const board = {};
    for (let r = 0; r < 8; r++) {
      const rank = 8 - r;
      let f = 0;
      for (const ch of rows[r]) {
        if (/\d/.test(ch)) {
          f += parseInt(ch, 10);
        } else {
          const sq = String.fromCharCode(97 + f) + rank;
          board[sq] = ch;
          f++;
        }
      }
    }
    return { board, turn: parts[1] };
  }

  function sqToXY(sq) {
    return [sq.charCodeAt(0) - 97, parseInt(sq[1], 10) - 1];
  }

  function xyToSq(x, y) {
    if (x < 0 || x > 7 || y < 0 || y > 7) return null;
    return String.fromCharCode(97 + x) + (y + 1);
  }

  function pieceColor(p) {
    return p === p.toUpperCase() ? 'w' : 'b';
  }

  function pseudoMoves(board, turn) {
    const moves = [];
    for (const [sq, p] of Object.entries(board)) {
      if (pieceColor(p) !== turn) continue;
      const [x, y] = sqToXY(sq);
      const pt = p.toLowerCase();

      if (pt === 'p') {
        const dir = turn === 'w' ? 1 : -1;
        const startRank = turn === 'w' ? 1 : 6;
        const promoRank = turn === 'w' ? 7 : 0;
        const f1 = xyToSq(x, y + dir);
        if (f1 && !board[f1]) {
          if (y + dir === promoRank) {
            moves.push(sq + f1 + 'q', sq + f1 + 'r', sq + f1 + 'n');
          } else {
            moves.push(sq + f1);
            if (y === startRank) {
              const f2 = xyToSq(x, y + 2 * dir);
              if (f2 && !board[f2]) moves.push(sq + f2);
            }
          }
        }
        for (const dx of [-1, 1]) {
          const fc = xyToSq(x + dx, y + dir);
          if (fc && board[fc] && pieceColor(board[fc]) !== turn) {
            if (y + dir === promoRank) {
              moves.push(sq + fc + 'q', sq + fc + 'r');
            } else {
              moves.push(sq + fc);
            }
          }
        }
      } else if (pt === 'n') {
        for (const [dx, dy] of [[1,2],[2,1],[-1,2],[-2,1],[1,-2],[2,-1],[-1,-2],[-2,-1]]) {
          const ns = xyToSq(x + dx, y + dy);
          if (ns && (!board[ns] || pieceColor(board[ns]) !== turn)) moves.push(sq + ns);
        }
      } else if (pt === 'b' || pt === 'r' || pt === 'q') {
        const dirs = [];
        if (pt !== 'r') dirs.push([1,1],[1,-1],[-1,1],[-1,-1]);
        if (pt !== 'b') dirs.push([1,0],[-1,0],[0,1],[0,-1]);
        for (const [dx, dy] of dirs) {
          let cx = x + dx, cy = y + dy;
          while (true) {
            const ns = xyToSq(cx, cy);
            if (!ns) break;
            if (!board[ns]) {
              moves.push(sq + ns);
            } else {
              if (pieceColor(board[ns]) !== turn) moves.push(sq + ns);
              break;
            }
            cx += dx;
            cy += dy;
          }
        }
      } else if (pt === 'k') {
        for (let dx = -1; dx <= 1; dx++) {
          for (let dy = -1; dy <= 1; dy++) {
            if (dx === 0 && dy === 0) continue;
            const ns = xyToSq(x + dx, y + dy);
            if (ns && (!board[ns] || pieceColor(board[ns]) !== turn)) moves.push(sq + ns);
          }
        }
      }
    }
    return moves;
  }

  function applyMove(board, uci) {
    const nb = { ...board };
    const from = uci.slice(0, 2);
    const to = uci.slice(2, 4);
    let piece = nb[from];
    delete nb[from];
    if (uci.length === 5 && piece) {
      piece = pieceColor(piece) === 'w' ? uci[4].toUpperCase() : uci[4].toLowerCase();
    }
    nb[to] = piece;
    return nb;
  }

  function isInCheck(board, color) {
    const kingCh = color === 'w' ? 'K' : 'k';
    const ksq = Object.keys(board).find((s) => board[s] === kingCh);
    if (!ksq) return true;
    const opp = color === 'w' ? 'b' : 'w';
    return pseudoMoves(board, opp).some((m) => m.slice(2, 4) === ksq);
  }

  function getLegalMoves(board, turn) {
    return pseudoMoves(board, turn).filter((m) => !isInCheck(applyMove(board, m), turn));
  }

  function isCheckmate(board, turn) {
    return isInCheck(board, turn) && getLegalMoves(board, turn).length === 0;
  }

  // Returns forcing mate-in-1 move if opponent has forced mate on next turn, else null
  function findMateIn1(board, turn) {
    const opp = turn === 'w' ? 'b' : 'w';
    for (const m of getLegalMoves(board, turn)) {
      if (isCheckmate(applyMove(board, m), opp)) return m;
    }
    return null;
  }

  function isForcingMateIn2Move(board, m1, turn) {
    const opp = turn === 'w' ? 'b' : 'w';
    const b1 = applyMove(board, m1);
    if (isCheckmate(b1, opp)) return { ok: true, immediateMate: true };
    const oppReplies = getLegalMoves(b1, opp);
    if (oppReplies.length === 0) return { ok: false };
    for (const rep of oppReplies) {
      const b2 = applyMove(b1, rep);
      if (!findMateIn1(b2, turn)) {
        return { ok: false };
      }
    }
    return { ok: true, immediateMate: false, sampleReply: oppReplies[0] };
  }

  window.chessLoadRandom = function (avoidSame = true) {
    let pool = CHESS_PUZZLES;
    if (avoidSame && chessState.currentPuzzle && CHESS_PUZZLES.length > 1) {
      pool = CHESS_PUZZLES.filter((p) => p.id !== chessState.currentPuzzle.id);
    }
    const picked = pool[Math.floor(Math.random() * pool.length)];
    loadChessPuzzle(picked);
  };

  window.chessResetCurrent = function () {
    if (chessState.currentPuzzle) {
      loadChessPuzzle(chessState.currentPuzzle);
    }
  };

  window.chessShowHint = function () {
    if (!chessState.currentPuzzle || chessState.status === 'solved') return;
    chessState.hintActive = true;
    const expectedUci = chessState.currentPuzzle.solution[chessState.stepIdx];
    const fromSq = expectedUci ? expectedUci.slice(0, 2) : null;
    if (fromSq) {
      chessState.selectedSq = fromSq;
      chessState.legalTargets = getLegalMoves(chessState.board, chessState.turn)
        .filter((m) => m.startsWith(fromSq))
        .map((m) => m.slice(2, 4));
    }
    setChessFeedback(`Hint: ${chessState.currentPuzzle.hint}`, 'hint');
    renderChessBoard();
  };

  function loadChessPuzzle(puzzle) {
    const parsed = parseFen(puzzle.fen);
    chessState.currentPuzzle = puzzle;
    chessState.board = parsed.board;
    chessState.turn = parsed.turn;
    chessState.playerColor = parsed.turn;
    chessState.selectedSq = null;
    chessState.legalTargets = [];
    chessState.lastMove = null;
    chessState.stepIdx = 0;
    chessState.status = 'playing';
    chessState.hintActive = false;

    const catEl = document.getElementById('chessPuzzleCategory');
    const titleEl = document.getElementById('chessPuzzleTitle');
    const turnEl = document.getElementById('chessTurnBanner');
    if (catEl) catEl.textContent = puzzle.category.toUpperCase();
    if (titleEl) titleEl.textContent = puzzle.title;
    if (turnEl) {
      turnEl.textContent = chessState.turn === 'w' ? 'White to Move' : 'Black to Move';
      turnEl.className = 'chess-turn-pill ' + (chessState.turn === 'w' ? 'turn-white' : 'turn-black');
    }
    setChessFeedback(`Find the ${puzzle.category.toLowerCase()} sequence. Click a piece to begin.`, 'neutral');
    renderChessBoard();
  }

  function setChessFeedback(msg, tone) {
    const el = document.getElementById('chessFeedback');
    if (!el) return;
    el.textContent = msg;
    el.className = 'chess-status-msg ' + (tone ? `status-${tone}` : '');
  }

  function renderChessBoard() {
    const container = document.getElementById('chessBoard');
    if (!container) return;

    const flip = chessState.playerColor === 'b';
    const flipKey = flip ? '1' : '0';
    if (!container._squares || container.dataset.flip !== flipKey || container.children.length !== 64) {
      container.innerHTML = '';
      container.dataset.flip = flipKey;
      const ranks = flip ? [1,2,3,4,5,6,7,8] : [8,7,6,5,4,3,2,1];
      const files = flip ? [7,6,5,4,3,2,1,0] : [0,1,2,3,4,5,6,7];
      const squares = [];

      for (let rIdx = 0; rIdx < 8; rIdx++) {
        for (let fIdx = 0; fIdx < 8; fIdx++) {
          const rank = ranks[rIdx];
          const file = files[fIdx];
          const sq = String.fromCharCode(97 + file) + rank;
          const baseClass = 'chess-square ' + ((file + rank) % 2 === 1 ? 'sq-light' : 'sq-dark');

          const sqDiv = document.createElement('div');
          sqDiv.className = baseClass;

          if (fIdx === 0) {
            const rLbl = document.createElement('span');
            rLbl.className = 'coord-rank';
            rLbl.textContent = String(rank);
            sqDiv.appendChild(rLbl);
          }
          if (rIdx === 7) {
            const fLbl = document.createElement('span');
            fLbl.className = 'coord-file';
            fLbl.textContent = String.fromCharCode(97 + file);
            sqDiv.appendChild(fLbl);
          }

          const pieceWrap = document.createElement('div');
          pieceWrap.className = 'chess-piece';
          pieceWrap.style.display = 'none';
          sqDiv.appendChild(pieceWrap);
          sqDiv.onclick = () => onChessSquareClick(sq);
          container.appendChild(sqDiv);
          squares.push({ sq, sqDiv, baseClass, pieceWrap, lastPiece: '' });
        }
      }
      container._squares = squares;
    }

    const lastFrom = chessState.lastMove ? chessState.lastMove.from : null;
    const lastTo = chessState.lastMove ? chessState.lastMove.to : null;
    const targets = chessState.legalTargets.length ? new Set(chessState.legalTargets) : null;

    for (let i = 0; i < 64; i++) {
      const item = container._squares[i];
      const sq = item.sq;
      const p = chessState.board[sq] || '';

      let cls = item.baseClass;
      if (chessState.selectedSq === sq) cls += ' sq-selected';
      if (lastFrom === sq || lastTo === sq) cls += ' sq-last-move';
      if (targets && targets.has(sq)) cls += p ? ' sq-target-capture' : ' sq-target-dot';
      if (item.sqDiv.className !== cls) item.sqDiv.className = cls;

      if (item.lastPiece !== p) {
        item.lastPiece = p;
        if (p) {
          item.pieceWrap.className = 'chess-piece ' + (pieceColor(p) === 'w' ? 'piece-w' : 'piece-b');
          item.pieceWrap.innerHTML = PIECE_SVGS[p.toLowerCase()];
          item.pieceWrap.style.display = '';
        } else {
          item.pieceWrap.innerHTML = '';
          item.pieceWrap.style.display = 'none';
        }
      }
    }
  }

  function onChessSquareClick(sq) {
    if (chessState.status !== 'playing') return;

    const legalMoves = getLegalMoves(chessState.board, chessState.turn);
    const clickedPiece = chessState.board[sq];

    // If a legal target square was clicked
    if (chessState.selectedSq && chessState.legalTargets.includes(sq)) {
      let matchingMoves = legalMoves.filter((m) => m.startsWith(chessState.selectedSq + sq));
      // Default pawn promotion to queen unless puzzle specifies rook
      let chosenUci = matchingMoves.find((m) => m.endsWith('q')) || matchingMoves[0];
      const expectedUci = chessState.currentPuzzle.solution[chessState.stepIdx];
      if (expectedUci && matchingMoves.includes(expectedUci)) {
        chosenUci = expectedUci;
      }
      executePlayerChessMove(chosenUci);
      return;
    }

    // Clicking own piece selects it
    if (clickedPiece && pieceColor(clickedPiece) === chessState.playerColor) {
      if (chessState.selectedSq === sq) {
        chessState.selectedSq = null;
        chessState.legalTargets = [];
      } else {
        chessState.selectedSq = sq;
        chessState.legalTargets = legalMoves
          .filter((m) => m.startsWith(sq))
          .map((m) => m.slice(2, 4));
      }
      renderChessBoard();
      return;
    }

    chessState.selectedSq = null;
    chessState.legalTargets = [];
    renderChessBoard();
  }

  function executePlayerChessMove(uci) {
    const puzzle = chessState.currentPuzzle;
    const expectedUci = puzzle.solution[chessState.stepIdx];
    const nextBoard = applyMove(chessState.board, uci);
    const opp = chessState.playerColor === 'w' ? 'b' : 'w';

    // Check immediate checkmate (solves Mate in 1 or final move of Mate in 2)
    if (isCheckmate(nextBoard, opp)) {
      chessState.board = nextBoard;
      chessState.lastMove = { from: uci.slice(0, 2), to: uci.slice(2, 4) };
      chessState.selectedSq = null;
      chessState.legalTargets = [];
      markChessSolved();
      return;
    }

    // If this is step 0 of a Mate-in-2 puzzle, verify either exact solution OR true forced M2
    const remainingSteps = puzzle.solution.length - chessState.stepIdx;
    if (remainingSteps === 3) {
      const forcingCheck = uci === expectedUci
        ? { ok: true, sampleReply: puzzle.solution[1] }
        : isForcingMateIn2Move(chessState.board, uci, chessState.playerColor);

      if (forcingCheck.ok) {
        chessState.board = nextBoard;
        chessState.turn = opp;
        chessState.lastMove = { from: uci.slice(0, 2), to: uci.slice(2, 4) };
        chessState.selectedSq = null;
        chessState.legalTargets = [];
        chessState.stepIdx += 1;
        chessState.status = 'waiting_opp';
        setChessFeedback('Brilliant sacrifice! Opponent is forced to respond...', 'good');
        renderChessBoard();

        const oppReply = uci === expectedUci ? puzzle.solution[1] : forcingCheck.sampleReply;
        setTimeout(() => {
          if (currentActivity !== 'chess' || chessState.currentPuzzle !== puzzle) return;
          chessState.board = applyMove(chessState.board, oppReply);
          chessState.turn = chessState.playerColor;
          chessState.lastMove = { from: oppReply.slice(0, 2), to: oppReply.slice(2, 4) };
          chessState.stepIdx += 1;
          chessState.status = 'playing';
          setChessFeedback('Now finish it — deliver checkmate!', 'good');
          renderChessBoard();
        }, 480);
        return;
      }
    }

    // Wrong move feedback (flash nudge without losing board state)
    chessState.selectedSq = null;
    chessState.legalTargets = [];
    setChessFeedback('Not quite — that gives the opponent room to escape. Try a sharper move!', 'warn');
    renderChessBoard();
  }

  function markChessSolved() {
    chessState.status = 'solved';
    chessState.solvedCount += 1;
    const streakEl = document.getElementById('chessStreakLabel');
    if (streakEl) streakEl.textContent = `Solved: ${chessState.solvedCount}`;
    setChessFeedback('Checkmate! Sharp pattern recognition. Try another puzzle when ready.', 'solved');
    renderChessBoard();
  }


  // ==========================================================
  // 2. CREATIVE FOCUS RESET — CONSTELLATION DRIFT & NEURO-RESET
  // ==========================================================
  const MIND_SPARKS = [
    'Look away at the farthest wall or corner of your room for 8 seconds, then soften back to center.',
    'Drop your shoulders 1 inch away from your ears and unclench your jaw as you trace slow loops.',
    'When you return to work, pick ONLY the tiniest 2-minute step first—momentum follows motion.',
    'Keep peripheral vision wide: notice both edges of your screen simultaneously without locking your eyes.',
    'Draw slow infinity loops (∞) with your cursor—rhythm resets mental tunnel vision.',
    'Ask yourself: What would make the next 25 minutes feel effortless instead of forced?',
    'Rest both palms gently over closed eyes for two full breath cycles if your screen feels harsh.',
  ];

  const creativeState = {
    rafId: null,
    breathIntervalId: null,
    particles: [],
    ripples: [],
    mouse: { x: -999, y: -999, prevX: -999, prevY: -999, active: false },
    paused: false,
    secondsLeft: 60,
    phaseTick: 0,
    sparkIdx: 0,
    audioCtx: null,
    masterGain: null,
    oscs: [],
    audioOn: false,
  };

  function startCreativeReset() {
    stopCreativeReset();
    creativeState.paused = false;
    creativeState.secondsLeft = 60;
    creativeState.phaseTick = 0;
    creativeState.particles = [];
    creativeState.ripples = [];
    const sparkPrompt = document.getElementById('mindSparkPrompt');
    if (sparkPrompt) sparkPrompt._calmOffered = false;

    const canvas = document.getElementById('creativeFlowCanvas');
    if (!canvas) return;

    resizeCreativeCanvas(canvas);
    requestAnimationFrame(() => resizeCreativeCanvas(canvas));
    window.addEventListener('resize', onCreativeResize);

    // Seed gentle initial ambient particles
    for (let i = 0; i < 28; i++) {
      spawnStarParticle(
        Math.random() * canvas.clientWidth,
        Math.random() * canvas.clientHeight,
        (Math.random() - 0.5) * 0.4,
        (Math.random() - 0.5) * 0.4,
        0.55 + Math.random() * 0.35
      );
    }

    canvas.onpointermove = (e) => {
      const rect = canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      const dx = creativeState.mouse.active ? x - creativeState.mouse.x : 0;
      const dy = creativeState.mouse.active ? y - creativeState.mouse.y : 0;
      creativeState.mouse = { x, y, prevX: x, prevY: y, active: true };

      const speed = Math.hypot(dx, dy);
      const count = Math.min(4, 1 + Math.floor(speed / 12));
      for (let i = 0; i < count; i++) {
        spawnStarParticle(
          x + (Math.random() - 0.5) * 14,
          y + (Math.random() - 0.5) * 14,
          dx * 0.03 + (Math.random() - 0.5) * 0.65,
          dy * 0.03 + (Math.random() - 0.5) * 0.65,
          1.0
        );
      }
    };

    canvas.onpointerdown = (e) => {
      const rect = canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      creativeState.ripples.push({ x, y, r: 6, alpha: 0.7 });
      for (let i = 0; i < 10; i++) {
        const angle = (Math.PI * 2 * i) / 10;
        spawnStarParticle(x, y, Math.cos(angle) * 1.15, Math.sin(angle) * 1.15, 1.0);
      }
    };

    canvas.onpointerleave = () => {
      creativeState.mouse.active = false;
    };

    updateBreathUI();
    creativeState.breathIntervalId = setInterval(() => {
      if (document.hidden || creativeState.paused) return;
      creativeState.phaseTick += 1;
      if (creativeState.secondsLeft > 0) {
        creativeState.secondsLeft -= 1;
      }
      updateBreathUI();
    }, 1000);

    const loop = () => {
      creativeState.rafId = null;
      if (document.hidden || currentActivity !== 'creative') return;
      drawCreativeFrame(canvas);
      creativeState.rafId = requestAnimationFrame(loop);
    };
    creativeState.onVisibilityChange = () => {
      if (!document.hidden && currentActivity === 'creative' && creativeState.rafId === null) {
        creativeState.rafId = requestAnimationFrame(loop);
      } else if (document.hidden && creativeState.rafId !== null) {
        cancelAnimationFrame(creativeState.rafId);
        creativeState.rafId = null;
      }
    };
    document.addEventListener('visibilitychange', creativeState.onVisibilityChange);
    if (!document.hidden) {
      creativeState.rafId = requestAnimationFrame(loop);
    }
  }

  function stopCreativeReset() {
    if (creativeState.rafId) {
      cancelAnimationFrame(creativeState.rafId);
      creativeState.rafId = null;
    }
    if (creativeState.onVisibilityChange) {
      document.removeEventListener('visibilitychange', creativeState.onVisibilityChange);
      creativeState.onVisibilityChange = null;
    }
    if (creativeState.breathIntervalId) {
      clearInterval(creativeState.breathIntervalId);
      creativeState.breathIntervalId = null;
    }
    const canvas = document.getElementById('creativeFlowCanvas');
    if (canvas) {
      canvas.onpointermove = null;
      canvas.onpointerdown = null;
      canvas.onpointerleave = null;
    }
    creativeState.particles = [];
    creativeState.ripples = [];
    const sparkPrompt = document.getElementById('mindSparkPrompt');
    if (sparkPrompt) sparkPrompt._calmOffered = false;
    if (creativeState._edgeBuckets) {
      creativeState._edgeBuckets[0].length = 0;
      creativeState._edgeBuckets[1].length = 0;
      creativeState._edgeBuckets[2].length = 0;
    }
    window.removeEventListener('resize', onCreativeResize);
    stopCreativeAudio();
  }

  function onCreativeResize() {
    const canvas = document.getElementById('creativeFlowCanvas');
    if (canvas) resizeCreativeCanvas(canvas);
  }

  function resizeCreativeCanvas(canvas) {
    const parent = canvas.parentElement;
    if (!parent) return;
    const dpr = window.devicePixelRatio || 1;
    const w = parent.clientWidth || 720;
    const h = parent.clientHeight || 420;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    canvas.style.width = w + 'px';
    canvas.style.height = h + 'px';
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function spawnStarParticle(x, y, vx, vy, alpha = 1.0) {
    if (creativeState.particles.length >= 85) {
      creativeState.particles.shift();
    }
    creativeState.particles.push({
      x,
      y,
      vx,
      vy,
      radius: 1.4 + Math.random() * 2.1,
      alpha,
      decay: 0.004 + Math.random() * 0.004,
      tone: Math.random() > 0.35 ? 1 : 0.72,
    });
  }

  const _EDGE_STYLES_DARK = [
    'rgba(255, 255, 255, 0.08)',
    'rgba(255, 255, 255, 0.20)',
    'rgba(255, 255, 255, 0.34)',
  ];
  const _EDGE_STYLES_LIGHT = [
    'rgba(30, 29, 26, 0.08)',
    'rgba(30, 29, 26, 0.19)',
    'rgba(30, 29, 26, 0.32)',
  ];
  const _MAX_EDGE_DIST_SQ = 11025; // 105 * 105

  function drawCreativeFrame(canvas) {
    const ctx = canvas.getContext('2d');
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    if (!w || !h) return;

    const isLight = document.documentElement.getAttribute('data-theme') === 'light';
    const fgRgb = isLight ? '30, 29, 26' : '244, 244, 245';
    const edgeStyles = isLight ? _EDGE_STYLES_LIGHT : _EDGE_STYLES_DARK;

    const TAU = Math.PI * 2;
    ctx.fillStyle = isLight ? 'rgba(226, 224, 218, 0.28)' : 'rgba(10, 10, 10, 0.28)';
    ctx.fillRect(0, 0, w, h);

    // Update & render ripples
    const ripples = creativeState.ripples;
    for (let i = ripples.length - 1; i >= 0; i--) {
      const rp = ripples[i];
      rp.r += 2.1;
      rp.alpha -= 0.015;
      if (rp.alpha <= 0) {
        ripples.splice(i, 1);
        continue;
      }
      ctx.beginPath();
      ctx.arc(rp.x, rp.y, rp.r, 0, TAU);
      ctx.strokeStyle = `rgba(${fgRgb}, ${rp.alpha * 0.5})`;
      ctx.lineWidth = 1.2;
      ctx.stroke();
    }

    // Gentle drift & replenish ambient stars so the field always feels alive
    const pts = creativeState.particles;
    if (pts.length < 24 && Math.random() < 0.08) {
      spawnStarParticle(
        Math.random() * w,
        Math.random() * h,
        (Math.random() - 0.5) * 0.35,
        (Math.random() - 0.5) * 0.35,
        0.65
      );
    }

    for (let i = pts.length - 1; i >= 0; i--) {
      const p = pts[i];
      p.x += p.vx;
      p.y += p.vy;
      p.vx *= 0.992;
      p.vy *= 0.992;
      p.alpha -= p.decay;

      if (p.alpha <= 0.02 || p.x < -30 || p.x > w + 30 || p.y < -30 || p.y > h + 30) {
        pts.splice(i, 1);
      }
    }

    // Batch constellation connections into 3 alpha buckets (avoids sqrt and N^2 stroke calls)
    if (!creativeState._edgeBuckets) creativeState._edgeBuckets = [[], [], []];
    const buckets = creativeState._edgeBuckets;
    buckets[0].length = 0;
    buckets[1].length = 0;
    buckets[2].length = 0;

    for (let i = 0; i < pts.length; i++) {
      const a = pts[i];
      for (let j = i + 1; j < pts.length; j++) {
        const b = pts[j];
        const dx = a.x - b.x;
        const dy = a.y - b.y;
        const d2 = dx * dx + dy * dy;
        if (d2 < _MAX_EDGE_DIST_SQ) {
          const minA = a.alpha < b.alpha ? a.alpha : b.alpha;
          const strength = (1 - Math.sqrt(d2) / 105) * minA;
          const bIdx = strength > 0.5 ? 2 : (strength > 0.22 ? 1 : 0);
          buckets[bIdx].push(a.x, a.y, b.x, b.y);
        }
      }
    }

    ctx.lineWidth = 0.8;
    for (let bi = 0; bi < 3; bi++) {
      const segs = buckets[bi];
      if (!segs.length) continue;
      ctx.beginPath();
      ctx.strokeStyle = edgeStyles[bi];
      for (let k = 0; k < segs.length; k += 4) {
        ctx.moveTo(segs[k], segs[k + 1]);
        ctx.lineTo(segs[k + 2], segs[k + 3]);
      }
      ctx.stroke();
    }

    // Draw monochrome particle cores
    for (let i = 0; i < pts.length; i++) {
      const a = pts[i];
      ctx.beginPath();
      ctx.arc(a.x, a.y, a.radius, 0, TAU);
      ctx.fillStyle = `rgba(${fgRgb}, ${a.alpha * 0.9 * (a.tone || 1)})`;
      ctx.fill();
    }
  }

  function updateBreathUI() {
    const timerEl = document.getElementById('creativeTimerLabel');
    const phaseEl = document.getElementById('breathPhaseLabel');
    const countEl = document.getElementById('breathCountLabel');
    const ringEl = document.getElementById('breathRingVisual');

    if (timerEl) {
      timerEl.textContent = creativeState.secondsLeft > 0
        ? `${creativeState.secondsLeft}s Reset`
        : 'Reset Complete ✦';
    }

    if (creativeState.secondsLeft === 0) {
      if (phaseEl) phaseEl.textContent = 'Recharged';
      if (countEl) countEl.textContent = '✓';
      if (ringEl) ringEl.style.transform = 'scale(1.06)';
      const sparkEl = document.getElementById('mindSparkPrompt');
      if (sparkEl && !sparkEl._calmOffered) {
        sparkEl._calmOffered = true;
        sparkEl.textContent = 'Focus cycle complete! Mental clarity restored.';
      }
      return;
    }

    const cycleSec = creativeState.phaseTick % 16; // 4-4-4-4 box cadence
    let phaseName = 'Inhale';
    let countdown = 4 - (cycleSec % 4);
    let scale = 1.0;

    if (cycleSec < 4) {
      phaseName = 'Inhale';
      scale = 0.84 + ((cycleSec + 1) / 4) * 0.34;
    } else if (cycleSec < 8) {
      phaseName = 'Hold';
      scale = 1.18;
    } else if (cycleSec < 12) {
      phaseName = 'Exhale';
      scale = 1.18 - (((cycleSec - 8) + 1) / 4) * 0.34;
    } else {
      phaseName = 'Soft Gaze';
      scale = 0.84;
    }

    if (phaseEl) phaseEl.textContent = creativeState.paused ? 'Paused' : phaseName;
    if (countEl) countEl.textContent = creativeState.paused ? '❚❚' : String(countdown);
    if (ringEl) ringEl.style.transform = `scale(${scale.toFixed(2)})`;
  }

  window.toggleCreativePause = function () {
    if (creativeState.secondsLeft === 0) {
      creativeState.secondsLeft = 60;
      creativeState.phaseTick = 0;
      creativeState.paused = false;
    } else {
      creativeState.paused = !creativeState.paused;
    }
    updateBreathUI();
  };

  window.clearCreativeCanvas = function () {
    creativeState.particles = [];
    creativeState.ripples = [];
    const sparkPrompt = document.getElementById('mindSparkPrompt');
    if (sparkPrompt) sparkPrompt._calmOffered = false;
  };

  window.nextMindSpark = function () {
    creativeState.sparkIdx = (creativeState.sparkIdx + 1) % MIND_SPARKS.length;
    const el = document.getElementById('mindSparkPrompt');
    if (el) el.textContent = MIND_SPARKS[creativeState.sparkIdx];
  };

  window.toggleCreativeAudio = function () {
    if (creativeState.audioOn) {
      stopCreativeAudio();
    } else {
      startCreativeAudio();
    }
  };

  function startCreativeAudio() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const master = ctx.createGain();
      master.gain.setValueAtTime(0.0001, ctx.currentTime);
      master.gain.linearRampToValueAtTime(0.045, ctx.currentTime + 1.0);

      const filter = ctx.createBiquadFilter();
      filter.type = 'lowpass';
      filter.frequency.value = 540;

      // Pure calming harmonic drone (216Hz + 324Hz + subtle 432Hz)
      const oscs = [];
      [216, 324, 432].forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const g = ctx.createGain();
        osc.type = idx === 1 ? 'triangle' : 'sine';
        osc.frequency.value = freq;
        g.gain.value = idx === 0 ? 0.55 : idx === 1 ? 0.25 : 0.2;
        osc.connect(g);
        g.connect(filter);
        osc.start();
        oscs.push(osc);
      });

      filter.connect(master);
      master.connect(ctx.destination);

      creativeState.audioCtx = ctx;
      creativeState.masterGain = master;
      creativeState.oscs = oscs;
      creativeState.audioOn = true;

      const btn = document.getElementById('creativeSoundBtn');
      if (btn) btn.textContent = '🔊 432Hz Calm Hum: On';
    } catch (e) {
      console.warn('Web Audio unavailable:', e);
    }
  }

  function stopCreativeAudio() {
    if (creativeState.oscs && creativeState.oscs.length) {
      creativeState.oscs.forEach((osc) => {
        try {
          osc.stop();
          osc.disconnect();
        } catch (e) {}
      });
      creativeState.oscs = [];
    }
    if (creativeState.audioCtx) {
      try {
        creativeState.audioCtx.close();
      } catch (e) {}
      creativeState.audioCtx = null;
      creativeState.masterGain = null;
    }
    creativeState.audioOn = false;
    const btn = document.getElementById('creativeSoundBtn');
    if (btn) btn.textContent = '🔈 432Hz Calm Hum: Off';
  }


  // ==========================================================
  // 3. PROCEDURAL RANDOM SUDOKU GENERATOR (UNIQUE SOLUTIONS)
  // ==========================================================
  const sudokuState = {
    puzzle: [],
    board: [],
    solution: [],
    selectedIdx: null,
    difficulty: 'quick',
    elapsedSec: 0,
    timerId: null,
    solved: false,
    showMistakes: false,
  };

  function shuffleArray(arr) {
    const a = [...arr];
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
  }

  function isValidPlacement(grid, idx, num) {
    const r = Math.floor(idx / 9);
    const c = idx % 9;
    const br = Math.floor(r / 3) * 3;
    const bc = Math.floor(c / 3) * 3;
    for (let i = 0; i < 9; i++) {
      if (grid[r * 9 + i] === num) return false;
      if (grid[i * 9 + c] === num) return false;
      if (grid[(br + Math.floor(i / 3)) * 9 + (bc + (i % 3))] === num) return false;
    }
    return true;
  }

  function fillSudokuGrid(grid) {
    const emptyIdx = grid.indexOf(0);
    if (emptyIdx === -1) return true;
    for (const num of shuffleArray([1, 2, 3, 4, 5, 6, 7, 8, 9])) {
      if (isValidPlacement(grid, emptyIdx, num)) {
        grid[emptyIdx] = num;
        if (fillSudokuGrid(grid)) return true;
        grid[emptyIdx] = 0;
      }
    }
    return false;
  }

  function countSudokuSolutions(grid, limit = 2) {
    // Pick empty cell with minimum remaining candidates for speed
    let bestIdx = -1;
    let bestCands = null;
    for (let i = 0; i < 81; i++) {
      if (grid[i] !== 0) continue;
      const cands = [];
      for (let n = 1; n <= 9; n++) {
        if (isValidPlacement(grid, i, n)) cands.push(n);
      }
      if (cands.length === 0) return 0;
      if (!bestCands || cands.length < bestCands.length) {
        bestIdx = i;
        bestCands = cands;
        if (cands.length === 1) break;
      }
    }
    if (bestIdx === -1) return 1;

    let count = 0;
    for (const n of bestCands) {
      grid[bestIdx] = n;
      count += countSudokuSolutions(grid, limit - count);
      grid[bestIdx] = 0;
      if (count >= limit) break;
    }
    return count;
  }

  function generateSudokuPuzzle(diff) {
    const solution = new Array(81).fill(0);
    fillSudokuGrid(solution);

    const puzzle = [...solution];
    const targetEmpty = diff === 'hard' ? 50 : diff === 'medium' ? 42 : 34;
    const indices = shuffleArray(Array.from({ length: 81 }, (_, i) => i));

    let removed = 0;
    for (const idx of indices) {
      if (removed >= targetEmpty) break;
      const backup = puzzle[idx];
      puzzle[idx] = 0;
      if (countSudokuSolutions([...puzzle], 2) !== 1) {
        puzzle[idx] = backup;
      } else {
        removed += 1;
      }
    }
    return { puzzle, solution };
  }

  window.sudokuNewGame = function (diff = sudokuState.difficulty, btnEl = null) {
    sudokuState.difficulty = diff;
    if (btnEl) {
      document.querySelectorAll('.diff-chip').forEach((c) => c.classList.remove('active'));
      btnEl.classList.add('active');
    } else {
      document.querySelectorAll('.diff-chip').forEach((c) => {
        c.classList.toggle('active', c.dataset.diff === diff);
      });
    }

    const { puzzle, solution } = generateSudokuPuzzle(diff);
    sudokuState.puzzle = puzzle;
    sudokuState.board = [...puzzle];
    sudokuState.solution = solution;
    sudokuState.selectedIdx = puzzle.indexOf(0);
    sudokuState.elapsedSec = 0;
    sudokuState.solved = false;
    sudokuState.showMistakes = false;

    const badge = document.getElementById('sudokuDiffBadge');
    if (badge) {
      badge.textContent = diff === 'hard' ? 'SHARP' : diff === 'medium' ? 'STANDARD' : 'QUICK RESET';
    }
    setSudokuFeedback('Select any blank cell and type 1–9 or use the pad below.', 'neutral');
    startSudokuTimer();
    renderSudokuGrid();
  };

  function startSudokuTimer() {
    stopSudokuTimer();
    updateSudokuTimerLabel();
    sudokuState.timerId = setInterval(() => {
      if (document.hidden || sudokuState.solved) return;
      sudokuState.elapsedSec += 1;
      updateSudokuTimerLabel();
    }, 1000);
  }

  function stopSudokuTimer() {
    if (sudokuState.timerId) {
      clearInterval(sudokuState.timerId);
      sudokuState.timerId = null;
    }
  }

  function updateSudokuTimerLabel() {
    const el = document.getElementById('sudokuTimerDisplay');
    if (!el) return;
    const mins = String(Math.floor(sudokuState.elapsedSec / 60)).padStart(2, '0');
    const secs = String(sudokuState.elapsedSec % 60).padStart(2, '0');
    el.textContent = `${mins}:${secs}`;
  }

  function setSudokuFeedback(msg, tone) {
    const el = document.getElementById('sudokuFeedback');
    if (!el) return;
    el.textContent = msg;
    el.className = 'chess-status-msg ' + (tone ? `status-${tone}` : '');
  }

  function renderSudokuGrid() {
    const gridEl = document.getElementById('sudokuGrid');
    if (!gridEl) return;

    if (!gridEl._cells || gridEl.children.length !== 81) {
      gridEl.innerHTML = '';
      const cells = [];
      for (let i = 0; i < 81; i++) {
        const r = Math.floor(i / 9);
        const c = i % 9;
        const cell = document.createElement('button');
        cell.type = 'button';
        let baseClass = 'sudoku-cell';
        if (c === 2 || c === 5) baseClass += ' border-right-bold';
        if (r === 2 || r === 5) baseClass += ' border-bottom-bold';
        cell.className = baseClass;
        cell.onclick = () => {
          sudokuState.selectedIdx = i;
          renderSudokuGrid();
        };
        gridEl.appendChild(cell);
        cells.push({ cell, baseClass, r, c, boxR: Math.floor(r / 3), boxC: Math.floor(c / 3) });
      }
      gridEl._cells = cells;
    }

    const sel = sudokuState.selectedIdx;
    const selVal = sel !== null ? sudokuState.board[sel] : 0;
    const selR = sel !== null ? Math.floor(sel / 9) : -1;
    const selC = sel !== null ? sel % 9 : -1;
    const selBoxR = Math.floor(selR / 3);
    const selBoxC = Math.floor(selC / 3);

    for (let i = 0; i < 81; i++) {
      const item = gridEl._cells[i];
      const val = sudokuState.board[i];
      const isGiven = sudokuState.puzzle[i] !== 0;

      let cls = item.baseClass;
      if (isGiven) cls += ' sudoku-given';
      else if (val !== 0) cls += ' sudoku-user';

      if (i === sel) {
        cls += ' sudoku-selected';
      } else if (
        sel !== null &&
        (item.r === selR || item.c === selC || (item.boxR === selBoxR && item.boxC === selBoxC))
      ) {
        cls += ' sudoku-peer';
      }

      if (selVal !== 0 && val === selVal && i !== sel) cls += ' sudoku-same-val';

      if (!isGiven && val !== 0) {
        if (hasCellConflict(i, val) || (sudokuState.showMistakes && val !== sudokuState.solution[i])) {
          cls += ' sudoku-error';
        }
      }

      if (item.cell.className !== cls) item.cell.className = cls;
      const txt = val === 0 ? '' : String(val);
      if (item.cell.textContent !== txt) item.cell.textContent = txt;
    }
  }

  function hasCellConflict(idx, num) {
    const r = Math.floor(idx / 9);
    const c = idx % 9;
    const br = Math.floor(r / 3) * 3;
    const bc = Math.floor(c / 3) * 3;
    for (let i = 0; i < 9; i++) {
      const ri = r * 9 + i;
      const ci = i * 9 + c;
      const bi = (br + Math.floor(i / 3)) * 9 + (bc + (i % 3));
      if (ri !== idx && sudokuState.board[ri] === num) return true;
      if (ci !== idx && sudokuState.board[ci] === num) return true;
      if (bi !== idx && sudokuState.board[bi] === num) return true;
    }
    return false;
  }

  window.sudokuInputNumber = function (num) {
    if (sudokuState.solved || sudokuState.selectedIdx === null) return;
    const idx = sudokuState.selectedIdx;
    if (sudokuState.puzzle[idx] !== 0) {
      setSudokuFeedback('That cell is fixed. Pick an empty cell.', 'warn');
      return;
    }

    sudokuState.showMistakes = false;
    sudokuState.board[idx] = num;

    if (num !== 0 && hasCellConflict(idx, num)) {
      setSudokuFeedback('Duplicate number detected in row, column, or 3×3 block.', 'warn');
    } else {
      setSudokuFeedback('Looking sharp—keep filling the grid.', 'neutral');
    }

    checkSudokuCompletion();
    renderSudokuGrid();
  };

  window.sudokuGiveHint = function () {
    if (sudokuState.solved) return;
    let target = sudokuState.selectedIdx;
    if (target === null || sudokuState.board[target] === sudokuState.solution[target]) {
      // Find first empty or incorrect cell
      const empties = [];
      for (let i = 0; i < 81; i++) {
        if (sudokuState.board[i] !== sudokuState.solution[i]) empties.push(i);
      }
      if (!empties.length) return;
      target = empties[Math.floor(Math.random() * empties.length)];
    }
    sudokuState.selectedIdx = target;
    sudokuState.board[target] = sudokuState.solution[target];
    setSudokuFeedback('Hint placed cleanly! Continue from here.', 'hint');
    checkSudokuCompletion();
    renderSudokuGrid();
  };

  window.sudokuCheckBoard = function () {
    if (sudokuState.solved) return;
    sudokuState.showMistakes = true;
    let errors = 0;
    for (let i = 0; i < 81; i++) {
      if (sudokuState.board[i] !== 0 && sudokuState.board[i] !== sudokuState.solution[i]) {
        errors++;
      }
    }
    if (errors === 0) {
      setSudokuFeedback('Zero mistakes so far! Every placed digit is valid.', 'good');
    } else {
      setSudokuFeedback(`Found ${errors} incorrect digit${errors > 1 ? 's' : ''} (highlighted in red).`, 'warn');
    }
    renderSudokuGrid();
  };

  function checkSudokuCompletion() {
    for (let i = 0; i < 81; i++) {
      if (sudokuState.board[i] !== sudokuState.solution[i]) return;
    }
    sudokuState.solved = true;
    stopSudokuTimer();
    setSudokuFeedback('Grid solved cleanly! Mental clarity restored.', 'solved');
  }

  function handleSudokuKeydown(e) {
    if (e.key >= '1' && e.key <= '9') {
      e.preventDefault();
      window.sudokuInputNumber(parseInt(e.key, 10));
    } else if (e.key === 'Backspace' || e.key === 'Delete' || e.key === '0') {
      e.preventDefault();
      window.sudokuInputNumber(0);
    } else if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) {
      e.preventDefault();
      let idx = sudokuState.selectedIdx !== null ? sudokuState.selectedIdx : 0;
      let r = Math.floor(idx / 9);
      let c = idx % 9;
      if (e.key === 'ArrowUp') r = (r + 8) % 9;
      if (e.key === 'ArrowDown') r = (r + 1) % 9;
      if (e.key === 'ArrowLeft') c = (c + 8) % 9;
      if (e.key === 'ArrowRight') c = (c + 1) % 9;
      sudokuState.selectedIdx = r * 9 + c;
      renderSudokuGrid();
    }
  }

  // ==========================================================
  // 4. WARM COZY NATURE & SUNSET SANCTUARY
  // ==========================================================
  const CALM_SCENES = [
    {
      id: 'sunlit_forest',
      title: 'Sunlit Emerald Forest Sanctuary',
      category: 'NATURE · WARM GREENERY',
      src: 'calm_scenes/sunlit_forest.jpg',
      thumb: 'calm_scenes/thumb_sunlit_forest.jpg',
      desc: 'Golden morning sunbeams filtering through a lush emerald canopy onto mossy woodland trails and a peaceful stream. Drop your shoulders and breathe deeply.',
    },
    {
      id: 'sunset_lake',
      title: 'Golden Sunset Over Mirror Lake',
      category: 'SUNSET · CALM WATERS',
      src: 'calm_scenes/sunset_lake.jpg',
      thumb: 'calm_scenes/thumb_sunset_lake.jpg',
      desc: 'A quiet rustic wooden dock resting over glassy amber waters as the sun dips below mountain pines. Soften your temples and unclench your jaw.',
    },
    {
      id: 'meadow_sunrise',
      title: 'Lush Wildflower Meadow at Dawn',
      category: 'SUNRISE · GREEN MEADOW',
      src: 'calm_scenes/meadow_sunrise.jpg',
      thumb: 'calm_scenes/thumb_meadow_sunrise.jpg',
      desc: 'Rolling green pastures and blooming wildflowers bathed in the warm glow of first light. Feel the gentle warmth wash away fatigue.',
    },
    {
      id: 'lavender_hills',
      title: 'Sunset Over Lavender Countryside',
      category: 'SUNSET · GOLDEN COUNTRYSIDE',
      src: 'calm_scenes/lavender_hills.jpg',
      thumb: 'calm_scenes/thumb_lavender_hills.jpg',
      desc: 'Endless blooming purple lavender fields rolling across pastoral green hills under soft golden clouds. Release all mental pressure.',
    },
    {
      id: 'autumn_canopy',
      title: 'Warm Sunlit Woodland Canopy',
      category: 'NATURE · COZY CANOPY',
      src: 'calm_scenes/autumn_canopy.jpg',
      thumb: 'calm_scenes/thumb_autumn_canopy.jpg',
      desc: 'Golden-amber and vibrant green leaves glowing in warm midday sunbeams over a mossy stone path. Ground yourself in peace.',
    },
    {
      id: 'misty_forest',
      title: 'Tranquil Alpine Lake at Sunrise',
      category: 'SUNRISE · ALPINE MIST',
      src: 'calm_scenes/misty_forest.jpg',
      thumb: 'calm_scenes/thumb_misty_forest.jpg',
      desc: 'Soft morning mist rising quietly over mirror-like mountain waters framed by tall evergreen pines. Ease into natural rhythm.',
    },
    {
      id: 'coastal_horizon',
      title: 'Twilight Coastal Pastel Horizon',
      category: 'SUNSET · WARM OCEAN',
      src: 'calm_scenes/coastal_horizon.jpg',
      thumb: 'calm_scenes/thumb_coastal_horizon.jpg',
      desc: 'Peaceful pastel waves lapping softly against the distant shore under an evening apricot and lavender twilight sky. Soften your gaze.',
    },
  ];

  const imageryState = {
    currentIndex: 0,
    autoplay: true,
    timerId: null,
    breathIntervalId: null,
    fadeTimerId: null,
    breathTick: 0,
  };

  function startImageryViewer() {
    stopImageryViewer();
    renderImageryThumbnails();
    window.imagerySelectScene(imageryState.currentIndex, false);
    startImageryAutoplay();
    startImageryBreathPacer();
  }

  function stopImageryViewer() {
    if (imageryState.timerId) {
      clearInterval(imageryState.timerId);
      imageryState.timerId = null;
    }
    if (imageryState.breathIntervalId) {
      clearInterval(imageryState.breathIntervalId);
      imageryState.breathIntervalId = null;
    }
    if (imageryState.fadeTimerId) {
      clearTimeout(imageryState.fadeTimerId);
      imageryState.fadeTimerId = null;
    }
  }

  function startImageryAutoplay() {
    if (imageryState.timerId) clearInterval(imageryState.timerId);
    if (!imageryState.autoplay) return;
    imageryState.timerId = setInterval(() => {
      if (!document.hidden) window.imageryNextScene(false);
    }, 9000);
  }

  function startImageryBreathPacer() {
    if (imageryState.breathIntervalId) clearInterval(imageryState.breathIntervalId);
    const label = document.getElementById('imageryBreathLabel');
    const breathCycles = [
      'Inhale softly (4s)... Fill your lungs gently',
      'Hold stillness (4s)... Quiet your thoughts',
      'Exhale slowly (4s)... Release all tension',
      'Rest in calm (4s)... Soften your shoulders',
    ];
    imageryState.breathIntervalId = setInterval(() => {
      if (document.hidden) return;
      imageryState.breathTick += 1;
      const step = Math.floor((imageryState.breathTick / 4) % breathCycles.length);
      if (label) label.textContent = breathCycles[step];
    }, 1000);
  }

  function renderImageryThumbnails() {
    const strip = document.getElementById('imageryThumbsStrip');
    if (!strip) return;
    strip.innerHTML = CALM_SCENES.map((scene, idx) => `
      <div class="imagery-thumb-card ${idx === imageryState.currentIndex ? 'active' : ''}" onclick="imagerySelectScene(${idx}, true)" data-index="${idx}">
        <img src="${scene.thumb}" alt="${scene.title}" class="thumb-img" loading="lazy">
        <div class="thumb-caption">
          <span class="thumb-idx">0${idx + 1}</span>
          <span class="thumb-title">${scene.title.split(' ').slice(0, 2).join(' ')}</span>
        </div>
      </div>
    `).join('');
  }

  window.imagerySelectScene = function (index, userInitiated = true) {
    if (index < 0) index = CALM_SCENES.length - 1;
    if (index >= CALM_SCENES.length) index = 0;
    imageryState.currentIndex = index;

    const scene = CALM_SCENES[index];
    const img = document.getElementById('imageryMainPhoto');
    const cat = document.getElementById('imageryCategory');
    const counter = document.getElementById('imageryCounter');

    if (img) {
      if (imageryState.fadeTimerId) clearTimeout(imageryState.fadeTimerId);
      img.classList.add('fading');
      imageryState.fadeTimerId = setTimeout(() => {
        imageryState.fadeTimerId = null;
        img.src = scene.src;
        img.alt = scene.title;
        img.classList.remove('fading');
      }, 180);
    }

    if (cat) cat.textContent = scene.category;
    if (counter) counter.textContent = `${index + 1} / ${CALM_SCENES.length}`;

    // Update active thumbnail
    const cards = document.querySelectorAll('.imagery-thumb-card');
    cards.forEach((card, idx) => {
      card.classList.toggle('active', idx === index);
    });

    if (userInitiated && imageryState.autoplay) {
      startImageryAutoplay();
    }
  };

  window.imageryNextScene = function (userInitiated = true) {
    window.imagerySelectScene(imageryState.currentIndex + 1, userInitiated);
  };

  window.imageryPrevScene = function (userInitiated = true) {
    window.imagerySelectScene(imageryState.currentIndex - 1, userInitiated);
  };

  window.imageryToggleAutoplay = function () {
    imageryState.autoplay = !imageryState.autoplay;
    const btn = document.getElementById('imageryAutoBtn');
    if (btn) {
      btn.textContent = imageryState.autoplay ? '❚❚ Pause' : '▶ Autoplay';
      btn.classList.toggle('paused', !imageryState.autoplay);
    }
    if (imageryState.autoplay) {
      startImageryAutoplay();
    } else if (imageryState.timerId) {
      clearInterval(imageryState.timerId);
      imageryState.timerId = null;
    }
  };
})();
