"""
LSP Engine for HyperRelay Agentic Core
======================================
The "Code Intelligence" - Semantic understanding of code structure.
Provides find_definition, find_references, get_signature, and rename_symbol.

Uses AST parsing for Python and regex/grep for other languages.

Author: HyperRelay Architect
Phase: 9 (Code Intelligence - LSP & Refactoring)
"""

import ast
import os
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional, Dict, Any, List, Set, Tuple


class SymbolType(str, Enum):
    """Types of code symbols."""
    FUNCTION = "function"
    CLASS = "class"
    METHOD = "method"
    VARIABLE = "variable"
    PARAMETER = "parameter"
    IMPORT = "import"
    CONSTANT = "constant"
    UNKNOWN = "unknown"


@dataclass
class Location:
    """A location in source code."""
    file_path: str
    line: int
    column: int = 0
    end_line: Optional[int] = None
    end_column: Optional[int] = None
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "file": self.file_path,
            "line": self.line,
            "column": self.column,
            "end_line": self.end_line,
            "end_column": self.end_column
        }
    
    def __str__(self) -> str:
        return f"{self.file_path}:{self.line}:{self.column}"


@dataclass
class Symbol:
    """A code symbol (function, class, variable, etc.)."""
    name: str
    symbol_type: SymbolType
    location: Location
    signature: Optional[str] = None
    docstring: Optional[str] = None
    parent: Optional[str] = None  # Parent class/function name
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "type": self.symbol_type.value,
            "location": self.location.to_dict(),
            "signature": self.signature,
            "docstring": self.docstring,
            "parent": self.parent
        }


@dataclass
class Reference:
    """A reference to a symbol."""
    location: Location
    context: str  # Line of code containing the reference
    is_definition: bool = False
    is_write: bool = False  # Assignment vs read
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "location": self.location.to_dict(),
            "context": self.context,
            "is_definition": self.is_definition,
            "is_write": self.is_write
        }


@dataclass
class RefactorPlan:
    """Plan for a multi-file refactoring operation."""
    operation: str  # e.g., "rename"
    old_value: str
    new_value: str
    affected_files: List[str] = field(default_factory=list)
    changes: List[Dict[str, Any]] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "operation": self.operation,
            "old_value": self.old_value,
            "new_value": self.new_value,
            "affected_files": self.affected_files,
            "total_changes": len(self.changes),
            "changes": self.changes
        }
    
    def summary(self) -> str:
        """Human-readable summary."""
        return (
            f"Refactor: {self.operation}\n"
            f"  {self.old_value} → {self.new_value}\n"
            f"  Files affected: {len(self.affected_files)}\n"
            f"  Total changes: {len(self.changes)}"
        )


class PythonAnalyzer:
    """
    AST-based analyzer for Python files.
    
    Provides accurate symbol detection using Python's ast module.
    """
    
    def __init__(self, file_path: str):
        self.file_path = file_path
        self.source: Optional[str] = None
        self.tree: Optional[ast.AST] = None
        self.lines: List[str] = []
        self._symbols: List[Symbol] = []
        self._parsed = False
    
    def parse(self) -> bool:
        """Parse the Python file."""
        try:
            with open(self.file_path, 'r', encoding='utf-8-sig') as f:
                self.source = f.read()
            self.lines = self.source.split('\n')
            self.tree = ast.parse(self.source, filename=self.file_path)
            self._parsed = True
            return True
        except (SyntaxError, FileNotFoundError, UnicodeDecodeError):
            return False
    
    def get_symbols(self) -> List[Symbol]:
        """Extract all symbols from the file."""
        if not self._parsed:
            if not self.parse():
                return []
        
        if self._symbols:
            return self._symbols
        
        self._symbols = []
        self._extract_symbols(self.tree)
        return self._symbols
    
    def _extract_symbols(self, node: ast.AST, parent: Optional[str] = None) -> None:
        """Recursively extract symbols from AST."""
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef):
                sig = self._get_function_signature(child)
                doc = ast.get_docstring(child)
                symbol = Symbol(
                    name=child.name,
                    symbol_type=SymbolType.METHOD if parent else SymbolType.FUNCTION,
                    location=Location(self.file_path, child.lineno, child.col_offset),
                    signature=sig,
                    docstring=doc,
                    parent=parent
                )
                self._symbols.append(symbol)
                self._extract_symbols(child, child.name)
                
            elif isinstance(child, ast.AsyncFunctionDef):
                sig = self._get_function_signature(child)
                doc = ast.get_docstring(child)
                symbol = Symbol(
                    name=child.name,
                    symbol_type=SymbolType.METHOD if parent else SymbolType.FUNCTION,
                    location=Location(self.file_path, child.lineno, child.col_offset),
                    signature=f"async {sig}",
                    docstring=doc,
                    parent=parent
                )
                self._symbols.append(symbol)
                self._extract_symbols(child, child.name)
                
            elif isinstance(child, ast.ClassDef):
                doc = ast.get_docstring(child)
                bases = ", ".join(
                    self._get_name(base) for base in child.bases
                )
                sig = f"class {child.name}({bases})" if bases else f"class {child.name}"
                symbol = Symbol(
                    name=child.name,
                    symbol_type=SymbolType.CLASS,
                    location=Location(self.file_path, child.lineno, child.col_offset),
                    signature=sig,
                    docstring=doc,
                    parent=parent
                )
                self._symbols.append(symbol)
                self._extract_symbols(child, child.name)
                
            elif isinstance(child, ast.Assign):
                # Module-level or class-level variables
                for target in child.targets:
                    if isinstance(target, ast.Name):
                        is_const = target.id.isupper()
                        symbol = Symbol(
                            name=target.id,
                            symbol_type=SymbolType.CONSTANT if is_const else SymbolType.VARIABLE,
                            location=Location(self.file_path, child.lineno, child.col_offset),
                            parent=parent
                        )
                        self._symbols.append(symbol)
            else:
                self._extract_symbols(child, parent)
    
    def _get_function_signature(self, node: ast.FunctionDef) -> str:
        """Build function signature string."""
        args = []
        
        # Regular args
        for arg in node.args.args:
            arg_str = arg.arg
            if arg.annotation:
                arg_str += f": {self._get_name(arg.annotation)}"
            args.append(arg_str)
        
        # *args
        if node.args.vararg:
            args.append(f"*{node.args.vararg.arg}")
        
        # **kwargs
        if node.args.kwarg:
            args.append(f"**{node.args.kwarg.arg}")
        
        sig = f"def {node.name}({', '.join(args)})"
        
        # Return type
        if node.returns:
            sig += f" -> {self._get_name(node.returns)}"
        
        return sig
    
    def _get_name(self, node: ast.AST) -> str:
        """Get name from an AST node."""
        if isinstance(node, ast.Name):
            return node.id
        elif isinstance(node, ast.Attribute):
            return f"{self._get_name(node.value)}.{node.attr}"
        elif isinstance(node, ast.Subscript):
            return f"{self._get_name(node.value)}[{self._get_name(node.slice)}]"
        elif isinstance(node, ast.Constant):
            return repr(node.value)
        else:
            return "..."
    
    def find_references(self, symbol_name: str) -> List[Reference]:
        """Find all references to a symbol in this file."""
        if not self._parsed:
            if not self.parse():
                return []
        
        references = []
        
        # Use regex for quick search (handles all cases)
        pattern = re.compile(r'\b' + re.escape(symbol_name) + r'\b')
        
        for i, line in enumerate(self.lines, 1):
            for match in pattern.finditer(line):
                # Check if it's a definition
                is_def = self._is_definition_line(line, symbol_name)
                is_write = '=' in line and match.start() < line.find('=')
                
                ref = Reference(
                    location=Location(self.file_path, i, match.start()),
                    context=line.strip(),
                    is_definition=is_def,
                    is_write=is_write or is_def
                )
                references.append(ref)
        
        return references
    
    def _is_definition_line(self, line: str, name: str) -> bool:
        """Check if this line defines the symbol."""
        stripped = line.strip()
        return (
            stripped.startswith(f"def {name}") or
            stripped.startswith(f"async def {name}") or
            stripped.startswith(f"class {name}") or
            re.match(rf'^{re.escape(name)}\s*=', stripped) is not None
        )


class LSPEngine:
    """
    Lightweight LSP Engine for code intelligence.
    
    Features:
    - find_definition: Locate symbol definition
    - find_references: Find all usages of a symbol
    - get_signature: Get function/class signature
    - rename_symbol: Multi-file refactoring
    
    Usage:
        lsp = LSPEngine(project_root="/path/to/project")
        
        # Find where a function is defined
        defn = lsp.find_definition("my_function")
        
        # Find all usages
        refs = lsp.find_references("my_variable")
        
        # Rename across files
        plan = lsp.plan_rename("old_name", "new_name")
    """
    
    # File extensions to analyze
    PYTHON_EXTENSIONS = {'.py', '.pyw'}
    JS_EXTENSIONS = {'.js', '.jsx', '.ts', '.tsx'}
    
    # Directories to skip
    SKIP_DIRS = {
        '.git', 'node_modules', '__pycache__', '.venv', 'venv',
        'env', '.hyperrelay', '.pinpals', 'dist', 'build', '.next'
    }
    
    def __init__(self, project_root: str):
        """
        Initialize the LSP engine.
        
        Args:
            project_root: Root directory of the project
        """
        self.project_root = Path(project_root).resolve()
        self._symbol_cache: Dict[str, List[Symbol]] = {}
        self._file_analyzers: Dict[str, PythonAnalyzer] = {}
    
    def _get_python_files(self) -> List[Path]:
        """Get all Python files in the project."""
        files = []
        for root, dirs, filenames in os.walk(self.project_root):
            # Skip excluded directories
            dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS]
            
            for filename in filenames:
                if Path(filename).suffix in self.PYTHON_EXTENSIONS:
                    files.append(Path(root) / filename)
        
        return files
    
    def _get_analyzer(self, file_path: str) -> Optional[PythonAnalyzer]:
        """Get or create analyzer for a file."""
        if file_path not in self._file_analyzers:
            analyzer = PythonAnalyzer(file_path)
            if analyzer.parse():
                self._file_analyzers[file_path] = analyzer
            else:
                return None
        return self._file_analyzers[file_path]
    
    def find_definition(self, symbol_name: str, context_file: Optional[str] = None) -> Optional[Symbol]:
        """
        Find the definition of a symbol.
        
        Args:
            symbol_name: Name of the symbol to find
            context_file: Optional file to prioritize in search
            
        Returns:
            Symbol if found, None otherwise
        """
        # Search context file first
        if context_file:
            analyzer = self._get_analyzer(context_file)
            if analyzer:
                for symbol in analyzer.get_symbols():
                    if symbol.name == symbol_name:
                        return symbol
        
        # Search all Python files
        for file_path in self._get_python_files():
            if str(file_path) == context_file:
                continue  # Already searched
            
            analyzer = self._get_analyzer(str(file_path))
            if analyzer:
                for symbol in analyzer.get_symbols():
                    if symbol.name == symbol_name:
                        return symbol
        
        return None
    
    def find_references(
        self, 
        symbol_name: str, 
        include_definition: bool = True
    ) -> List[Reference]:
        """
        Find all references to a symbol across the project.
        
        Args:
            symbol_name: Name of the symbol to find
            include_definition: Include the definition in results
            
        Returns:
            List of Reference objects
        """
        all_refs = []
        
        for file_path in self._get_python_files():
            analyzer = self._get_analyzer(str(file_path))
            if analyzer:
                refs = analyzer.find_references(symbol_name)
                if not include_definition:
                    refs = [r for r in refs if not r.is_definition]
                all_refs.extend(refs)
        
        return all_refs
    
    def get_signature(self, function_name: str) -> Optional[str]:
        """
        Get the signature of a function or class.
        
        Args:
            function_name: Name of the function/class
            
        Returns:
            Signature string if found
        """
        symbol = self.find_definition(function_name)
        if symbol:
            return symbol.signature
        return None
    
    def get_symbols_in_file(self, file_path: str) -> List[Symbol]:
        """Get all symbols defined in a file."""
        analyzer = self._get_analyzer(file_path)
        if analyzer:
            return analyzer.get_symbols()
        return []
    
    def plan_rename(
        self,
        old_name: str,
        new_name: str,
        context_path: Optional[str] = None
    ) -> RefactorPlan:
        """
        Create a plan for renaming a symbol across the project.
        
        Args:
            old_name: Current symbol name
            new_name: New symbol name
            context_path: Optional path to limit scope
            
        Returns:
            RefactorPlan with all proposed changes
        """
        plan = RefactorPlan(
            operation="rename",
            old_value=old_name,
            new_value=new_name
        )
        
        # Find all references
        refs = self.find_references(old_name, include_definition=True)
        
        # Group by file
        files_seen: Set[str] = set()
        
        for ref in refs:
            file_path = ref.location.file_path
            
            # Apply context_path filter if specified
            if context_path:
                try:
                    Path(file_path).relative_to(context_path)
                except ValueError:
                    continue  # File not under context_path
            
            files_seen.add(file_path)
            
            plan.changes.append({
                "file": file_path,
                "line": ref.location.line,
                "column": ref.location.column,
                "old_text": old_name,
                "new_text": new_name,
                "context": ref.context,
                "is_definition": ref.is_definition
            })
        
        plan.affected_files = sorted(files_seen)
        
        return plan
    
    def execute_rename(self, plan: RefactorPlan) -> Dict[str, Any]:
        """
        Execute a rename refactoring plan.
        
        Args:
            plan: RefactorPlan from plan_rename()
            
        Returns:
            Result dict with success status and details
        """
        if plan.operation != "rename":
            return {"success": False, "error": "Only rename operations supported"}
        
        modified_files = []
        errors = []
        
        # Group changes by file
        changes_by_file: Dict[str, List[Dict]] = {}
        for change in plan.changes:
            file_path = change["file"]
            if file_path not in changes_by_file:
                changes_by_file[file_path] = []
            changes_by_file[file_path].append(change)
        
        # Apply changes to each file
        for file_path, file_changes in changes_by_file.items():
            try:
                with open(file_path, 'r', encoding='utf-8-sig') as f:
                    content = f.read()
                
                # Use word boundary replacement
                pattern = re.compile(r'\b' + re.escape(plan.old_value) + r'\b')
                new_content = pattern.sub(plan.new_value, content)
                
                if new_content != content:
                    with open(file_path, 'w', encoding='utf-8') as f:
                        f.write(new_content)
                    modified_files.append(file_path)
                    
                    # Clear cache for this file
                    if file_path in self._file_analyzers:
                        del self._file_analyzers[file_path]
                        
            except Exception as e:
                errors.append({"file": file_path, "error": str(e)})
        
        return {
            "success": len(errors) == 0,
            "modified_files": modified_files,
            "errors": errors,
            "total_changes": len(plan.changes)
        }
    
    def search_symbols(self, query: str, limit: int = 20) -> List[Symbol]:
        """
        Search for symbols matching a query.
        
        Args:
            query: Search query (supports partial matching)
            limit: Maximum results to return
            
        Returns:
            List of matching symbols
        """
        results = []
        query_lower = query.lower()
        
        for file_path in self._get_python_files():
            if len(results) >= limit:
                break
            
            analyzer = self._get_analyzer(str(file_path))
            if analyzer:
                for symbol in analyzer.get_symbols():
                    if query_lower in symbol.name.lower():
                        results.append(symbol)
                        if len(results) >= limit:
                            break
        
        return results


# Factory function
def create_lsp_engine(project_root: str) -> LSPEngine:
    """Create a new LSPEngine instance."""
    return LSPEngine(project_root=project_root)
